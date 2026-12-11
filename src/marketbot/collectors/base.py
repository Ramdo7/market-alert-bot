"""Common pieces for news collectors."""

from __future__ import annotations

import html
import re
from typing import Protocol

from marketbot.models import NewsItem


class SourceError(RuntimeError):
    """A source could not be fetched or parsed."""


class Source(Protocol):
    name: str

    def fetch(self) -> list[NewsItem]:
        """Return the items currently published by the source. Raise on failure."""
        ...


_BLOCK_TAGS = re.compile(r"<\s*(br|/p|/div|/li)\s*/?>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\r\f\v]+")
_NEWLINES = re.compile(r"\n{3,}")


def html_to_text(raw: str, max_len: int | None = None) -> str:
    """Very small HTML-to-text converter, good enough for feed summaries and posts."""
    text = _BLOCK_TAGS.sub("\n", raw or "")
    text = html.unescape(_TAGS.sub("", text))
    text = _SPACES.sub(" ", text)
    text = _NEWLINES.sub("\n\n", text).strip()
    if max_len is not None and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text
