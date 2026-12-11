"""Truth Social collector.

Truth Social has no official API, but it runs a Mastodon fork whose public
endpoints serve the timelines of prominent accounts. The site sits behind
Cloudflare, which rejects plain Python HTTP clients, so we use curl_cffi to
present a browser-like TLS fingerprint. If this breaks, the trumpstruth.org
RSS mirror in sources.yaml keeps alerts flowing (both share the same post id,
so a post seen through both is only processed once).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from marketbot.collectors.base import SourceError, html_to_text
from marketbot.models import Kind, NewsItem

log = logging.getLogger(__name__)

API_BASE = "https://truthsocial.com/api/v1"


class TruthSocialSource:
    def __init__(
        self, name: str, handle: str, account_id: str | None = None, timeout: float = 20
    ) -> None:
        self.name = name
        self.handle = handle.lstrip("@")
        self._account_id = account_id
        self._timeout = timeout
        self._session: Any = None

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if self._session is None:
            from curl_cffi import requests as cffi  # imported lazily: heavy native lib

            self._session = cffi.Session(impersonate="chrome")
        try:
            response = self._session.get(f"{API_BASE}{path}", params=params, timeout=self._timeout)
        except Exception as exc:  # curl_cffi raises its own exception hierarchy
            raise SourceError(f"{self.name}: {exc}") from exc
        if response.status_code != 200:
            raise SourceError(f"{self.name}: HTTP {response.status_code} for {path}")
        try:
            return response.json()
        except ValueError as exc:  # e.g. a Cloudflare challenge page
            raise SourceError(f"{self.name}: non-JSON response for {path}") from exc

    def _resolve_account_id(self) -> str:
        if self._account_id is None:
            account = self._get("/accounts/lookup", {"acct": self.handle})
            self._account_id = str(account["id"])
            log.info("Resolved Truth Social @%s to account id %s", self.handle, self._account_id)
        return self._account_id

    def fetch(self) -> list[NewsItem]:
        account_id = self._resolve_account_id()
        statuses = self._get(
            f"/accounts/{account_id}/statuses", {"exclude_replies": "true", "limit": 20}
        )
        return [item for s in statuses if (item := self.status_to_item(s)) is not None]

    def status_to_item(self, status: dict[str, Any]) -> NewsItem | None:
        reblog = status.get("reblog")
        text = html_to_text((reblog or status).get("content", ""))
        if reblog:
            author = (reblog.get("account") or {}).get("acct", "?")
            text = f"[ReTruth de @{author}] {text}"
        if not text.strip():
            return None  # media-only post: nothing for the LLM to judge
        created = datetime.fromisoformat(status["created_at"].replace("Z", "+00:00"))
        return NewsItem(
            source=self.name,
            kind=Kind.TRUMP,
            title=html_to_text(text, max_len=200),
            summary=html_to_text(text, max_len=2000),
            url=status.get("url") or f"https://truthsocial.com/@{self.handle}/{status['id']}",
            published_at=created,
            external_id=f"truth:{status['id']}",
            publisher="Truth Social",
        )
