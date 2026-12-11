"""Core data types shared across the pipeline."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field, field_validator


class Kind(StrEnum):
    """Where an item comes from; drives pre-filtering and alert thresholds."""

    NEWS = "news"  # media outlets and aggregators
    OFFICIAL = "official"  # central banks, company newsrooms, regulators
    TRUMP = "trump"  # Donald Trump's own posts


class Asset(StrEnum):
    """Tracked assets. Codes are what the LLM must return."""

    SP500 = "SP500"
    NDX = "NDX"
    MSCI_EM = "MSCI_EM"
    NVDA = "NVDA"
    ANT = "ANT"
    OIL = "OIL"
    BTC = "BTC"


ASSET_DESCRIPTIONS: dict[Asset, str] = {
    Asset.SP500: "S&P 500 index",
    Asset.NDX: "Nasdaq 100 index",
    Asset.MSCI_EM: "MSCI Emerging Markets index",
    Asset.NVDA: "Nvidia stock (NVDA)",
    Asset.ANT: "Anthropic stock (Nasdaq: ANT)",
    Asset.OIL: "Crude oil (Brent / WTI)",
    Asset.BTC: "Bitcoin",
}

ASSET_LABELS_ES: dict[Asset, str] = {
    Asset.SP500: "S&P 500",
    Asset.NDX: "Nasdaq 100",
    Asset.MSCI_EM: "MSCI Emergentes",
    Asset.NVDA: "Nvidia",
    Asset.ANT: "Anthropic",
    Asset.OIL: "Petróleo",
    Asset.BTC: "Bitcoin",
}


# --------------------------------------------------------------------------- items

_TRACKING_PARAMS = re.compile(r"^(utm_|fbclid|gclid|mc_|cmpid|ref$|src$)", re.IGNORECASE)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def canonical_url(url: str) -> str:
    """Lower-case host, drop fragment and tracking query parameters."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)]
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), "")
    )


def normalize_text(text: str) -> str:
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def _digest(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:20]


@dataclass(frozen=True, slots=True)
class NewsItem:
    source: str
    kind: Kind
    title: str
    url: str
    published_at: datetime | None  # timezone-aware (UTC) when known
    summary: str = ""
    external_id: str | None = None  # stable cross-source id, e.g. "truth:1177..."
    publisher: str | None = None  # original outlet when the source is an aggregator

    def dedup_keys(self) -> list[str]:
        """Keys under which this item is remembered.

        An item counts as already seen if *any* key matches, so the same story
        arriving through two feeds (or the same Trump post from two mirrors) is
        only processed once.
        """
        keys = []
        if self.url:
            keys.append("url:" + _digest(canonical_url(self.url)))
        if self.external_id:
            keys.append("id:" + self.external_id)
        if self.kind is not Kind.TRUMP:
            norm = normalize_text(self.title)
            if len(norm) >= 20:  # short titles collide too easily
                keys.append("title:" + _digest(norm))
        return keys


# --------------------------------------------------------------------- assessments


class AssetImpact(BaseModel):
    asset: Asset
    direction: Literal["up", "down", "mixed"]
    confidence: Literal["low", "medium", "high"] = "medium"


class Assessment(BaseModel):
    """What the LLM says about one item."""

    item_id: int
    impact_score: int = Field(ge=0, le=10)
    event_key: str = ""
    duplicate_of: str | None = None
    headline_es: str = ""
    summary_es: str = ""
    assets: list[AssetImpact] = Field(default_factory=list)
    reason: str = ""

    @field_validator("assets", mode="before")
    @classmethod
    def _drop_unknown_assets(cls, value: Any) -> Any:
        """Ignore assets outside our list instead of rejecting the whole assessment."""
        if not isinstance(value, list):
            return []
        valid = {a.value for a in Asset}
        return [v for v in value if isinstance(v, dict) and v.get("asset") in valid]

    @field_validator("duplicate_of", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        return value or None


@dataclass(frozen=True, slots=True)
class RecentAlert:
    event_key: str
    headline_es: str
    sent_at: datetime
