from __future__ import annotations

import httpx

from conftest import FIXTURES
from marketbot.collectors import RssSource, TruthSocialSource
from marketbot.collectors.base import html_to_text
from marketbot.models import Kind


def _rss(kind: Kind = Kind.NEWS, **kw) -> RssSource:
    return RssSource("Test", "https://example.com/feed", kind, httpx.Client(), **kw)


def test_google_news_strips_publisher_suffix():
    items = _rss().parse((FIXTURES / "google_news.xml").read_bytes())
    assert items[0].title == "Nvidia shares tumble after US tightens AI chip export rules"
    assert items[0].publisher == "Reuters"
    assert items[0].published_at is not None and items[0].published_at.tzinfo is not None


def test_trump_archive_exposes_original_truth_id():
    source = _rss(Kind.TRUMP, external_id_field="truth_originalid", external_id_prefix="truth:")
    [item] = source.parse((FIXTURES / "trumpstruth.xml").read_bytes())
    assert item.external_id == "truth:117763600257404139"
    assert "semiconductors" in item.summary
    assert "id:truth:117763600257404139" in item.dedup_keys()


def test_truthsocial_status_and_archive_share_dedup_key():
    status = {
        "id": "117763600257404139",
        "created_at": "2026-12-10T19:12:15.000Z",
        "url": "https://truthsocial.com/@realDonaldTrump/117763600257404139",
        "content": "<p>Effective immediately, a 50% Tariff on all semiconductors.</p>",
        "reblog": None,
    }
    item = TruthSocialSource("TS", "realDonaldTrump").status_to_item(status)
    assert item is not None and item.kind is Kind.TRUMP
    assert "id:truth:117763600257404139" in item.dedup_keys()


def test_truthsocial_skips_media_only_posts_and_labels_reposts():
    source = TruthSocialSource("TS", "realDonaldTrump")
    base = {"id": "1", "created_at": "2026-12-10T19:00:00Z", "url": "https://t/1"}
    assert source.status_to_item({**base, "content": "", "reblog": None}) is None
    repost = source.status_to_item(
        {**base, "content": "", "reblog": {"content": "<p>Big news</p>", "account": {"acct": "x"}}}
    )
    assert repost is not None and repost.title.startswith("[ReTruth de @x] Big news")


def test_invalid_feed_raises():
    import pytest

    from marketbot.collectors import SourceError

    with pytest.raises(SourceError):
        _rss().parse(b"<html>Cloudflare challenge</html>")


def test_html_to_text():
    assert html_to_text("<p>One&amp;two</p><p>Three<br/>four</p>") == "One&two\nThree\nfour"
    assert html_to_text("abcdef", max_len=4) == "abc…"
