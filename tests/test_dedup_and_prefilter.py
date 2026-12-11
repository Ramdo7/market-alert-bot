from __future__ import annotations

from conftest import make_item
from marketbot.models import Kind, canonical_url
from marketbot.prefilter import is_candidate


def test_canonical_url_drops_tracking_and_fragment():
    assert canonical_url("https://WWW.X.com/a/?utm_source=t&id=3#top") == "https://www.x.com/a?id=3"


def test_same_story_from_two_feeds_is_seen_once(storage):
    a = make_item("Fed unexpectedly raises rates by 50 basis points", url="https://a.com/1")
    b = make_item("Fed Unexpectedly Raises Rates by 50 Basis Points!", url="https://b.com/2")
    assert storage.filter_unseen([a, b]) == [a]
    storage.mark_seen([a])
    assert storage.filter_unseen([b]) == []


def test_trump_posts_are_not_deduplicated_by_text(storage):
    one = make_item("Thank you!", kind=Kind.TRUMP, url="https://t/1", external_id="truth:1")
    two = make_item("Thank you!", kind=Kind.TRUMP, url="https://t/2", external_id="truth:2")
    assert len(storage.filter_unseen([one, two])) == 2


def test_purge_keeps_recent_keys(storage):
    storage.mark_seen([make_item("Oil jumps as OPEC announces surprise output cut")])
    assert storage.purge_seen(older_than_days=7) == 0


def test_prefilter_keeps_market_news_and_drops_noise():
    assert is_candidate(make_item("Nvidia shares tumble after new export rules"))
    assert is_candidate(make_item("OPEC+ agrees surprise cut to oil output"))
    assert not is_candidate(make_item("I'm 62 and my wife wants to buy Nvidia stock"))
    assert not is_candidate(make_item("Celebrity chef opens new restaurant in Brooklyn"))
    assert not is_candidate(make_item("Opinion: Why the Fed is wrong"))


def test_prefilter_lets_all_trump_and_official_items_through():
    assert is_candidate(make_item("Happy Thanksgiving to all!", kind=Kind.TRUMP))
    assert is_candidate(make_item("Board announces meeting schedule", kind=Kind.OFFICIAL))
