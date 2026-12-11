"""RSS/Atom collector, plus a helper for Google News search feeds."""

from __future__ import annotations

import calendar
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote_plus

import feedparser
import httpx

from marketbot.collectors.base import SourceError, html_to_text
from marketbot.models import Kind, NewsItem

GOOGLE_NEWS_URL = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"


def _entry_datetime(entry: Any) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime.fromtimestamp(calendar.timegm(parsed), tz=UTC)


class RssSource:
    def __init__(
        self,
        name: str,
        url: str,
        kind: Kind,
        http: httpx.Client,
        *,
        external_id_field: str | None = None,
        external_id_prefix: str = "",
    ) -> None:
        self.name = name
        self.url = url
        self.kind = kind
        self._http = http
        self._external_id_field = external_id_field
        self._external_id_prefix = external_id_prefix

    def fetch(self) -> list[NewsItem]:
        try:
            response = self._http.get(self.url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SourceError(f"{self.name}: {exc}") from exc
        return self.parse(response.content)

    def parse(self, content: bytes) -> list[NewsItem]:
        feed = feedparser.parse(content)
        # An HTML error page (e.g. a bot challenge) parses as "no entries, no version".
        if not feed.entries and (feed.bozo or not feed.version):
            reason = feed.get("bozo_exception") or "not an RSS/Atom document"
            raise SourceError(f"{self.name}: invalid feed ({reason})")
        items = []
        for entry in feed.entries:
            item = self._to_item(entry)
            if item is not None:
                items.append(item)
        return items

    def _to_item(self, entry: Any) -> NewsItem | None:
        title = html_to_text(entry.get("title", ""))
        link = entry.get("link", "")
        if not title or not link:
            return None

        publisher = (entry.get("source") or {}).get("title")
        # Google News appends " - Publisher" to every title; drop it so the
        # same story from the outlet's own feed deduplicates against it.
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(publisher) - 3].rstrip()

        external_id = None
        if self._external_id_field and entry.get(self._external_id_field):
            external_id = f"{self._external_id_prefix}{entry.get(self._external_id_field)}"

        max_summary = 2000 if self.kind is Kind.TRUMP else 600
        summary = html_to_text(entry.get("summary", ""), max_len=max_summary)
        if self.kind is Kind.TRUMP:
            # For posts the "title" is just a truncated copy of the text.
            title = html_to_text(title, max_len=200)
            summary = summary or title

        return NewsItem(
            source=self.name,
            kind=self.kind,
            title=title,
            url=link,
            published_at=_entry_datetime(entry),
            summary=summary if summary != title else "",
            external_id=external_id,
            publisher=publisher,
        )


def google_news_source(name: str, query: str, kind: Kind, http: httpx.Client) -> RssSource:
    """Google News search feed. Add `when:1h` to the query to get only fresh results."""
    return RssSource(name, GOOGLE_NEWS_URL.format(query=quote_plus(query)), kind, http)
