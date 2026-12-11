"""One polling cycle: collect -> deduplicate -> pre-filter -> LLM triage -> alert."""

from __future__ import annotations

import html
import logging
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from marketbot.classifier import Classifier
from marketbot.collectors import Source
from marketbot.config import Settings
from marketbot.models import Assessment, Kind, NewsItem, RecentAlert
from marketbot.notifier import Notifier, format_alert
from marketbot.prefilter import is_candidate
from marketbot.storage import DailyStats, Storage

log = logging.getLogger(__name__)


@dataclass
class CycleReport:
    fetched: int = 0
    new: int = 0
    candidates: int = 0
    assessed: int = 0
    alerts_sent: int = 0
    failed_sources: list[str] = field(default_factory=list)
    warmup: bool = False


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        sources: Sequence[Source],
        storage: Storage,
        classifier: Classifier,
        notifier: Notifier,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self.sources = list(sources)
        self.storage = storage
        self.classifier = classifier
        self.notifier = notifier
        self._clock = clock
        self._source_failures: dict[str, int] = {}

    # ------------------------------------------------------------------ main flow

    def run_cycle(self, *, warmup: bool = True) -> CycleReport:
        now = self._clock()
        day = self._local_date(now).isoformat()
        report = CycleReport()

        items = self._collect(report)
        report.fetched = len(items)
        cutoff = now - timedelta(minutes=self.settings.max_item_age_minutes)
        fresh = [i for i in items if i.published_at is None or i.published_at >= cutoff]
        new_items = self.storage.filter_unseen(fresh)
        report.new = len(new_items)

        # First run ever: remember the current backlog without alerting on it,
        # otherwise the bot would start by sending hours-old news.
        if self.storage.get_kv("initialized") is None:
            self.storage.set_kv("initialized", now.isoformat())
            if warmup:
                self.storage.mark_seen(new_items)
                report.warmup = True
                log.info("Warm-up: marked %d current items as seen", len(new_items))
                return report

        candidates = [i for i in new_items if is_candidate(i)]
        rejected = [i for i in new_items if not is_candidate(i)]
        self.storage.mark_seen(rejected)
        self.storage.add_stats(day, items_new=len(rejected))
        report.candidates = len(candidates)

        # Trump and official sources first, then the newest news.
        candidates.sort(key=lambda i: (i.kind is Kind.NEWS, -_timestamp(i)))
        pending: list[tuple[NewsItem, Assessment]] = []
        # Would-be alerts from earlier batches of this same cycle, shown to the LLM
        # alongside the real recent alerts so it can flag cross-batch duplicates.
        in_cycle: list[RecentAlert] = []
        for start in range(0, len(candidates), self.settings.llm_batch_size):
            batch = candidates[start : start + self.settings.llm_batch_size]
            if self._over_budget(day):
                rest = candidates[start:]
                self.storage.mark_seen(rest)
                self.storage.add_stats(day, items_new=len(rest))
                self._warn_budget_once(day, skipped=len(rest))
                break
            assessed = self._assess_batch(batch, now, day, report, in_cycle)
            pending += assessed
            in_cycle += [
                RecentAlert(a.event_key, a.headline_es or item.title, now)
                for item, a in assessed
                if a.event_key and a.impact_score >= self._threshold(item)
            ]

        report.alerts_sent = self._dispatch(pending, now, day)
        self._maybe_heartbeat(now)
        self._maybe_purge(day)
        return report

    def _assess_batch(
        self,
        batch: Sequence[NewsItem],
        now: datetime,
        day: str,
        report: CycleReport,
        in_cycle: Sequence[RecentAlert] = (),
    ) -> list[tuple[NewsItem, Assessment]]:
        recent = [*in_cycle, *self.storage.recent_alerts(now - timedelta(hours=24))]
        try:
            result = self.classifier.assess(batch, recent)
        except Exception:
            # Items are not marked as seen, so they are retried next cycle
            # (until they exceed MAX_ITEM_AGE_MINUTES).
            log.exception("LLM classification failed for a batch of %d items", len(batch))
            return []
        self.storage.mark_seen(batch)
        self.storage.add_stats(
            day,
            items_new=len(batch),
            candidates=len(batch),
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        report.assessed += len(batch)

        assessed = []
        for idx, assessment in sorted(result.assessments.items()):
            item = batch[idx]
            level = logging.INFO if assessment.impact_score >= 6 else logging.DEBUG
            log.log(
                level,
                "score=%d [%s] %s | %s",
                assessment.impact_score,
                item.source,
                item.title[:90],
                assessment.reason,
            )
            assessed.append((item, assessment))
        return assessed

    def _dispatch(self, pending: list[tuple[NewsItem, Assessment]], now: datetime, day: str) -> int:
        recent_keys = {
            a.event_key
            for a in self.storage.recent_alerts(now - timedelta(hours=24))
            if a.event_key
        }
        # Event keys of items in this cycle that clear the threshold: an item marked as a
        # duplicate of one of them is dropped, whichever of the two scored higher.
        candidate_keys = {
            a.event_key
            for item, a in pending
            if a.event_key and a.impact_score >= self._threshold(item)
        }
        quiet = self.settings.is_quiet(now.astimezone(self.settings.tz).hour)
        sent = 0
        # Highest score first, so when several items cover one event the best one wins.
        for item, assessment in sorted(pending, key=lambda p: p[1].impact_score, reverse=True):
            if assessment.impact_score < self._threshold(item):
                continue
            dup = assessment.duplicate_of
            if assessment.event_key in recent_keys or (
                dup and dup != assessment.event_key and dup in recent_keys | candidate_keys
            ):
                log.info("Skipping duplicate event %s: %s", assessment.event_key, item.title[:80])
                continue
            if (
                self.storage.get_stats(day).alerts >= self.settings.max_alerts_per_day
                and assessment.impact_score < 10
            ):
                log.warning("Daily alert cap reached, not sending: %s", item.title[:80])
                continue
            try:
                self.notifier.send(format_alert(item, assessment, now), silent=quiet)
            except Exception:
                log.exception("Failed to deliver alert for %s", item.url)
                continue
            self.storage.record_alert(item, assessment, now)
            self.storage.add_stats(day, alerts=1)
            if assessment.event_key:
                recent_keys.add(assessment.event_key)
            sent += 1
            log.info("ALERT sent (%d/10): %s", assessment.impact_score, assessment.headline_es)
        return sent

    def _threshold(self, item: NewsItem) -> int:
        if item.kind is Kind.TRUMP:
            return self.settings.trump_min_impact_score
        return self.settings.min_impact_score

    # --------------------------------------------------------------- collection

    def _collect(self, report: CycleReport) -> list[NewsItem]:
        items: list[NewsItem] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(source.fetch): source for source in self.sources}
            for future in as_completed(futures):
                source = futures[future]
                try:
                    fetched = future.result()
                except Exception as exc:
                    report.failed_sources.append(source.name)
                    self._on_source_failure(source.name, exc)
                    continue
                self._on_source_success(source.name)
                items.extend(fetched)
        return items

    def _on_source_failure(self, name: str, exc: Exception) -> None:
        count = self._source_failures.get(name, 0) + 1
        self._source_failures[name] = count
        log.warning("Source %s failed (%d in a row): %s", name, count, exc)
        if count == self.settings.source_failure_alert_cycles:
            self._send_system(
                f"⚠️ La fuente <b>{_esc(name)}</b> lleva {count} ciclos fallando.\n"
                f"<code>{_esc(str(exc)[:300])}</code>"
            )

    def _on_source_success(self, name: str) -> None:
        if self._source_failures.get(name, 0) >= self.settings.source_failure_alert_cycles:
            self._send_system(f"✅ La fuente <b>{_esc(name)}</b> vuelve a funcionar.")
        self._source_failures[name] = 0

    # ------------------------------------------------------- budget / housekeeping

    def cost_usd(self, stats: DailyStats) -> float:
        return (
            stats.input_tokens * self.settings.llm_input_price_per_mtok
            + stats.output_tokens * self.settings.llm_output_price_per_mtok
        ) / 1_000_000

    def _over_budget(self, day: str) -> bool:
        return self.cost_usd(self.storage.get_stats(day)) >= self.settings.daily_llm_budget_usd

    def _warn_budget_once(self, day: str, skipped: int) -> None:
        log.warning("Daily LLM budget reached; skipped %d items", skipped)
        if self.storage.get_kv("budget_warned") != day:
            self.storage.set_kv("budget_warned", day)
            self._send_system(
                f"💸 Presupuesto diario de IA alcanzado "
                f"({self.settings.daily_llm_budget_usd:.2f} $). "
                "No se analizarán más noticias hasta mañana."
            )

    def _maybe_heartbeat(self, now: datetime) -> None:
        hour = self.settings.heartbeat_hour
        local_today = self._local_date(now)
        if hour is None or now.astimezone(self.settings.tz).hour < hour:
            return
        if self.storage.get_kv("last_heartbeat") == local_today.isoformat():
            return
        self.storage.set_kv("last_heartbeat", local_today.isoformat())
        stats = self.storage.get_stats((local_today - timedelta(days=1)).isoformat())
        failing = [
            n
            for n, c in self._source_failures.items()
            if c >= self.settings.source_failure_alert_cycles
        ]
        self._send_system(
            "💓 <b>Resumen de ayer</b>\n"
            f"Noticias nuevas: {stats.items_new}\n"
            f"Analizadas por la IA: {stats.candidates}\n"
            f"Avisos enviados: {stats.alerts}\n"
            f"Coste IA estimado: {self.cost_usd(stats):.3f} $\n"
            f"Fuentes caídas: {_esc(', '.join(failing)) if failing else 'ninguna'}",
            silent=True,
        )

    def _maybe_purge(self, day: str) -> None:
        if self.storage.get_kv("last_purge") != day:
            removed = self.storage.purge_seen(older_than_days=7)
            self.storage.set_kv("last_purge", day)
            log.info("Purged %d old dedup keys", removed)

    def _send_system(self, text: str, *, silent: bool = False) -> None:
        try:
            self.notifier.send(text, silent=silent)
        except Exception:
            log.exception("Failed to send system message")

    def _local_date(self, now: datetime) -> date:
        return now.astimezone(self.settings.tz).date()


def _timestamp(item: NewsItem) -> float:
    return item.published_at.timestamp() if item.published_at else 0.0


def _esc(text: str) -> str:
    return html.escape(text)
