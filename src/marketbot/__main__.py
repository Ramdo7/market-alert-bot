"""Command-line entry point: `python -m marketbot <command>`."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from marketbot import health
from marketbot.classifier import AnthropicClassifier
from marketbot.collectors import build_sources
from marketbot.config import Settings, load_source_configs
from marketbot.notifier import ConsoleNotifier, Notifier, TelegramNotifier
from marketbot.pipeline import Pipeline
from marketbot.storage import Storage

log = logging.getLogger("marketbot")


class ConfigError(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"Configuration error: {message}")


def _http_client(settings: Settings) -> httpx.Client:
    return httpx.Client(
        timeout=15, follow_redirects=True, headers={"User-Agent": settings.http_user_agent}
    )


def _telegram(settings: Settings) -> TelegramNotifier:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        raise ConfigError("set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or use --dry-run)")
    return TelegramNotifier(
        settings.telegram_bot_token.get_secret_value(), settings.telegram_chat_id
    )


def _db_path(settings: Settings, *, dry_run: bool) -> Path:
    # A dry run gets its own database so it never affects the real bot's memory.
    return settings.db_path.with_suffix(".dry-run.db") if dry_run else settings.db_path


def build_pipeline(settings: Settings, *, dry_run: bool) -> Pipeline:
    if not settings.anthropic_api_key:
        raise ConfigError("set ANTHROPIC_API_KEY")
    http = _http_client(settings)
    sources = build_sources(load_source_configs(settings.sources_file), http)
    db_path = _db_path(settings, dry_run=dry_run)
    notifier: Notifier = ConsoleNotifier() if dry_run else _telegram(settings)
    classifier = AnthropicClassifier(
        settings.anthropic_api_key.get_secret_value(), settings.anthropic_model
    )
    return Pipeline(settings, sources, Storage(db_path), classifier, notifier)


def cmd_once(settings: Settings, args: argparse.Namespace) -> int:
    pipeline = build_pipeline(settings, dry_run=args.dry_run)
    report = pipeline.run_cycle(warmup=not args.no_warmup)
    log.info("Cycle report: %s", report)
    return 0


def cmd_run(settings: Settings, args: argparse.Namespace) -> int:
    pipeline = build_pipeline(settings, dry_run=args.dry_run)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):  # SIGTERM is what `docker stop` sends
        signal.signal(sig, lambda *_: stop.set())

    log.info(
        "Polling %d sources every %ds with model %s",
        len(pipeline.sources),
        settings.poll_interval_seconds,
        settings.anthropic_model,
    )
    beat = health.heartbeat_path(_db_path(settings, dry_run=args.dry_run))
    while not stop.is_set():
        started = time.monotonic()
        try:
            report = pipeline.run_cycle()
            health.touch(beat)
            log.info(
                "Cycle: fetched=%d new=%d candidates=%d assessed=%d alerts=%d failed=%s",
                report.fetched,
                report.new,
                report.candidates,
                report.assessed,
                report.alerts_sent,
                report.failed_sources or "-",
            )
        except Exception:
            log.exception("Cycle crashed; will retry next interval")
        stop.wait(max(5.0, settings.poll_interval_seconds - (time.monotonic() - started)))
    log.info("Stopped")
    return 0


def cmd_check_sources(settings: Settings, _: argparse.Namespace) -> int:
    http = _http_client(settings)
    sources = build_sources(load_source_configs(settings.sources_file), http)
    now = datetime.now(UTC)
    failures = 0
    for source in sources:
        try:
            items = source.fetch()
        except Exception as exc:
            failures += 1
            print(f"FAIL  {source.name:<40} {exc}")
            continue
        dated = [i.published_at for i in items if i.published_at]
        age = f"newest {int((now - max(dated)).total_seconds() // 60)} min ago" if dated else ""
        print(f"OK    {source.name:<40} {len(items):>3} items  {age}")
    return 1 if failures else 0


def cmd_healthcheck(settings: Settings, _: argparse.Namespace) -> int:
    """Exit 0 if the polling loop completed a cycle recently (used by Docker)."""
    max_age = max(3 * settings.poll_interval_seconds, 600)
    return 0 if health.is_healthy(health.heartbeat_path(settings.db_path), max_age) else 1


def cmd_test_telegram(settings: Settings, _: argparse.Namespace) -> int:
    _telegram(settings).send("✅ <b>Market alert bot</b>: conexión con Telegram correcta.")
    print("Test message sent.")
    return 0


def cmd_telegram_chat_id(settings: Settings, _: argparse.Namespace) -> int:
    """Print chat ids from recent messages to the bot (send it any message first)."""
    if not settings.telegram_bot_token:
        raise ConfigError("set TELEGRAM_BOT_TOKEN")
    token = settings.telegram_bot_token.get_secret_value()
    response = httpx.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15)
    if response.status_code != 200:  # not raise_for_status(): its message includes the token
        print(f"Telegram error {response.status_code}: {response.text[:200]}")
        return 1
    chats = {
        u["message"]["chat"]["id"]: u["message"]["chat"].get("first_name") or "?"
        for u in response.json().get("result", [])
        if "message" in u
    }
    if not chats:
        print("No messages found. Open your bot in Telegram, send it /start, and retry.")
        return 1
    for chat_id, name in chats.items():
        print(f"TELEGRAM_CHAT_ID={chat_id}   ({name})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="marketbot", description="Telegram alerts for market-moving breaking news."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="poll sources forever (production mode)")
    run.add_argument("--dry-run", action="store_true", help="print alerts instead of sending")
    run.set_defaults(func=cmd_run)

    once = sub.add_parser("once", help="run a single cycle and exit")
    once.add_argument("--dry-run", action="store_true", help="print alerts instead of sending")
    once.add_argument(
        "--no-warmup",
        action="store_true",
        help="on a fresh database, analyse current news instead of only marking it as seen",
    )
    once.set_defaults(func=cmd_once)

    sub.add_parser("check-sources", help="fetch every source once and report").set_defaults(
        func=cmd_check_sources
    )
    sub.add_parser("healthcheck", help="exit 0 if the loop ran recently").set_defaults(
        func=cmd_healthcheck
    )
    sub.add_parser("test-telegram", help="send a test message").set_defaults(func=cmd_test_telegram)
    sub.add_parser("telegram-chat-id", help="show your chat id").set_defaults(
        func=cmd_telegram_chat_id
    )

    args = parser.parse_args(argv)
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
    for noisy in ("httpx", "httpx2", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return args.func(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
