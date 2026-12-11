"""SQLite persistence: seen items, sent alerts, daily stats and a small key/value store."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from marketbot.models import Assessment, NewsItem, RecentAlert

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_keys (
    key        TEXT PRIMARY KEY,
    first_seen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at      INTEGER NOT NULL,
    event_key    TEXT NOT NULL,
    headline_es  TEXT NOT NULL,
    impact_score INTEGER NOT NULL,
    assets_json  TEXT NOT NULL,
    source       TEXT NOT NULL,
    url          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_sent_at ON alerts(sent_at);
CREATE TABLE IF NOT EXISTS daily_stats (
    day           TEXT PRIMARY KEY,  -- local date, YYYY-MM-DD
    items_new     INTEGER NOT NULL DEFAULT 0,
    candidates    INTEGER NOT NULL DEFAULT 0,
    alerts        INTEGER NOT NULL DEFAULT 0,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_STAT_COLUMNS = {"items_new", "candidates", "alerts", "input_tokens", "output_tokens"}


@dataclass(frozen=True, slots=True)
class DailyStats:
    day: str
    items_new: int = 0
    candidates: int = 0
    alerts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class Storage:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # -------------------------------------------------------------- dedup (layer 1)

    def filter_unseen(self, items: Iterable[NewsItem]) -> list[NewsItem]:
        """Items not seen before, also de-duplicated within the given batch."""
        fresh: list[NewsItem] = []
        batch_keys: set[str] = set()
        for item in items:
            keys = item.dedup_keys()
            if batch_keys.intersection(keys) or self._any_seen(keys):
                continue
            batch_keys.update(keys)
            fresh.append(item)
        return fresh

    def _any_seen(self, keys: list[str]) -> bool:
        if not keys:
            return False
        marks = ",".join("?" * len(keys))
        row = self._db.execute(f"SELECT 1 FROM seen_keys WHERE key IN ({marks}) LIMIT 1", keys)
        return row.fetchone() is not None

    def mark_seen(self, items: Iterable[NewsItem]) -> None:
        now = int(time.time())
        rows = [(key, now) for item in items for key in item.dedup_keys()]
        with self._db:
            self._db.executemany("INSERT OR IGNORE INTO seen_keys VALUES (?, ?)", rows)

    def purge_seen(self, older_than_days: int = 7) -> int:
        cutoff = int(time.time()) - older_than_days * 86400
        with self._db:
            cur = self._db.execute("DELETE FROM seen_keys WHERE first_seen < ?", (cutoff,))
        return cur.rowcount

    # ------------------------------------------------------------------- alerts

    def record_alert(self, item: NewsItem, assessment: Assessment, sent_at: datetime) -> None:
        assets = [a.model_dump(mode="json") for a in assessment.assets]
        with self._db:
            self._db.execute(
                "INSERT INTO alerts (sent_at, event_key, headline_es, impact_score, assets_json,"
                " source, url) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    int(sent_at.timestamp()),
                    assessment.event_key,
                    assessment.headline_es,
                    assessment.impact_score,
                    json.dumps(assets),
                    item.source,
                    item.url,
                ),
            )

    def recent_alerts(self, since: datetime) -> list[RecentAlert]:
        rows = self._db.execute(
            "SELECT event_key, headline_es, sent_at FROM alerts WHERE sent_at >= ?"
            " ORDER BY sent_at DESC LIMIT 50",
            (int(since.timestamp()),),
        )
        return [
            RecentAlert(key, headline, datetime.fromtimestamp(ts, tz=UTC))
            for key, headline, ts in rows
        ]

    # -------------------------------------------------------------- daily stats

    def add_stats(self, day: str, **increments: int) -> None:
        unknown = set(increments) - _STAT_COLUMNS
        if unknown:
            raise ValueError(f"unknown stat columns: {unknown}")
        if not increments:
            return
        cols = ", ".join(increments)
        updates = ", ".join(f"{c} = {c} + excluded.{c}" for c in increments)
        marks = ", ".join("?" * (len(increments) + 1))
        with self._db:
            self._db.execute(
                f"INSERT INTO daily_stats (day, {cols}) VALUES ({marks})"
                f" ON CONFLICT(day) DO UPDATE SET {updates}",
                (day, *increments.values()),
            )

    def get_stats(self, day: str) -> DailyStats:
        row = self._db.execute(
            "SELECT day, items_new, candidates, alerts, input_tokens, output_tokens"
            " FROM daily_stats WHERE day = ?",
            (day,),
        ).fetchone()
        return DailyStats(*row) if row else DailyStats(day)

    # ---------------------------------------------------------------- key/value

    def get_kv(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_kv(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO kv VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
