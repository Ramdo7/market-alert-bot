"""News collectors and a factory that builds them from sources.yaml."""

from __future__ import annotations

import httpx

from marketbot.collectors.base import Source, SourceError
from marketbot.collectors.rss import RssSource, google_news_source
from marketbot.collectors.truthsocial import TruthSocialSource
from marketbot.config import SourceConfig

__all__ = ["RssSource", "Source", "SourceError", "TruthSocialSource", "build_sources"]


def build_sources(configs: list[SourceConfig], http: httpx.Client) -> list[Source]:
    sources: list[Source] = []
    for cfg in configs:
        if cfg.type == "rss":
            assert cfg.url is not None
            sources.append(
                RssSource(
                    cfg.name,
                    cfg.url,
                    cfg.kind,
                    http,
                    external_id_field=cfg.external_id_field,
                    external_id_prefix=cfg.external_id_prefix,
                )
            )
        elif cfg.type == "google_news":
            assert cfg.query is not None
            sources.append(google_news_source(cfg.name, cfg.query, cfg.kind, http))
        elif cfg.type == "truthsocial":
            assert cfg.handle is not None
            sources.append(TruthSocialSource(cfg.name, cfg.handle, cfg.account_id))
    return sources
