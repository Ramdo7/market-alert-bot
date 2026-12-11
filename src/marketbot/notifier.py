"""Telegram delivery and message formatting."""

from __future__ import annotations

import html
import logging
import time
from datetime import datetime
from typing import Protocol

import httpx

from marketbot.models import ASSET_LABELS_ES, Assessment, Kind, NewsItem

log = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"

_ARROWS = {"up": "🟢 ▲ sube", "down": "🔴 ▼ baja", "mixed": "🟡 ◆ incierto"}
_CONFIDENCE_ES = {"low": "baja", "medium": "media", "high": "alta"}


class Notifier(Protocol):
    def send(self, text: str, *, silent: bool = False) -> None: ...


def format_alert(item: NewsItem, assessment: Assessment, now: datetime) -> str:
    """Render one alert as Telegram HTML."""
    e = html.escape
    icon = "🇺🇸" if item.kind is Kind.TRUMP else ("🏛️" if item.kind is Kind.OFFICIAL else "🚨")
    origin = "Trump en Truth Social" if item.kind is Kind.TRUMP else (item.publisher or item.source)

    lines = [f"{icon} <b>{e(assessment.headline_es or item.title)}</b>", ""]
    if assessment.summary_es:
        lines += [e(assessment.summary_es), ""]
    if assessment.assets:
        lines.append("<b>Activos:</b>")
        for impact in assessment.assets:
            label = ASSET_LABELS_ES[impact.asset]
            conf = _CONFIDENCE_ES[impact.confidence]
            lines.append(f"• {label}: {_ARROWS[impact.direction]} (confianza {conf})")
        lines.append("")

    meta = f"Impacto {assessment.impact_score}/10 · {e(origin)}"
    if item.published_at:
        minutes = max(0, int((now - item.published_at).total_seconds() // 60))
        meta += f" · hace {minutes} min"
    lines.append(f"<i>{meta}</i>")
    lines.append(f'<a href="{e(item.url, quote=True)}">Fuente original</a>')
    return "\n".join(lines)


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, http: httpx.Client | None = None) -> None:
        self._url = TELEGRAM_API.format(token=token)
        self._chat_id = chat_id
        self._http = http or httpx.Client(timeout=15)

    def send(self, text: str, *, silent: bool = False) -> None:
        payload = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": silent,
        }
        for attempt in range(3):
            response = self._http.post(self._url, json=payload)
            if response.status_code == 429:  # rate limited: Telegram says how long to wait
                retry_after = response.json().get("parameters", {}).get("retry_after", 5)
                log.warning("Telegram rate limit, retrying in %ss", retry_after)
                time.sleep(min(retry_after, 60))
                continue
            if response.status_code >= 500 and attempt < 2:
                time.sleep(2**attempt)
                continue
            if response.status_code != 200:
                # Never log the URL: it contains the bot token.
                raise RuntimeError(f"Telegram error {response.status_code}: {response.text[:200]}")
            return
        raise RuntimeError("Telegram: giving up after retries")


class ConsoleNotifier:
    """Prints alerts instead of sending them (dry-run mode)."""

    def send(self, text: str, *, silent: bool = False) -> None:
        flag = " (silencioso)" if silent else ""
        print(f"\n────────── TELEGRAM{flag} ──────────\n{text}\n", flush=True)
