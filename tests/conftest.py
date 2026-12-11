from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from marketbot.classifier import ClassificationResult
from marketbot.config import Settings
from marketbot.models import Assessment, Kind, NewsItem, RecentAlert
from marketbot.storage import Storage

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 10, 19, 15, tzinfo=UTC)  # 20:15 in Madrid


def make_item(title: str, *, kind: Kind = Kind.NEWS, minutes_ago: int = 5, **kw) -> NewsItem:
    slug = "-".join(title.lower().split())[:60]
    return NewsItem(
        source=kw.pop("source", "Test feed"),
        kind=kind,
        title=title,
        url=kw.pop("url", f"https://example.com/{slug}"),
        published_at=NOW - timedelta(minutes=minutes_ago),
        **kw,
    )


class FakeClassifier:
    """Scores items by looking up their title in a dict; records every call."""

    def __init__(self, scores: dict[str, dict], *, fail: bool = False) -> None:
        self.scores = scores
        self.fail = fail
        self.calls: list[list[NewsItem]] = []
        self.recent_seen: list[list[RecentAlert]] = []

    def assess(
        self, items: Sequence[NewsItem], recent_alerts: Sequence[RecentAlert]
    ) -> ClassificationResult:
        self.calls.append(list(items))
        self.recent_seen.append(list(recent_alerts))
        if self.fail:
            raise RuntimeError("API down")
        result = ClassificationResult(input_tokens=1000 * len(items), output_tokens=100)
        for idx, item in enumerate(items):
            spec = {"impact_score": 2, "event_key": f"evt-{idx}", "reason": "test"}
            spec.update(self.scores.get(item.title, {}))
            result.assessments[idx] = Assessment(item_id=idx, **spec)
        return result


class FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[tuple[str, bool]] = []

    def send(self, text: str, *, silent: bool = False) -> None:
        self.messages.append((text, silent))


class StaticSource:
    def __init__(self, name: str, items: list[NewsItem] | None = None, error: bool = False):
        self.name = name
        self.items = items or []
        self.error = error

    def fetch(self) -> list[NewsItem]:
        if self.error:
            raise RuntimeError("boom")
        return list(self.items)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        heartbeat_hour=None,
        quiet_hours="",
        source_failure_alert_cycles=3,
    )


@pytest.fixture
def storage() -> Storage:
    return Storage(":memory:")
