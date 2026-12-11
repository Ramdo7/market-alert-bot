from __future__ import annotations

from datetime import timedelta

from conftest import NOW, FakeClassifier, FakeNotifier, StaticSource, make_item
from marketbot.models import Kind
from marketbot.pipeline import Pipeline

BIG = {
    "impact_score": 9,
    "event_key": "us-chip-tariffs",
    "headline_es": "EE. UU. impone aranceles del 50 % a los semiconductores",
    "summary_es": "Trump anuncia aranceles inmediatos a todos los chips importados.",
    "assets": [{"asset": "NVDA", "direction": "down", "confidence": "high"}],
}


def _pipeline(settings, storage, items, scores, **kw):
    sources = kw.pop("sources", None) or [StaticSource("feed", items)]
    classifier = kw.pop("classifier", None) or FakeClassifier(scores)
    notifier = FakeNotifier()
    pipe = Pipeline(settings, sources, storage, classifier, notifier, clock=lambda: NOW, **kw)
    return pipe, classifier, notifier


def test_first_cycle_is_warmup_and_sends_nothing(settings, storage):
    item = make_item("Nvidia plunges after export ban")
    pipe, classifier, notifier = _pipeline(settings, storage, [item], {item.title: BIG})
    report = pipe.run_cycle()
    assert report.warmup and classifier.calls == [] and notifier.messages == []
    # The same item later is already known.
    assert pipe.run_cycle().new == 0


def test_important_item_triggers_one_alert(settings, storage):
    storage.set_kv("initialized", "x")
    item = make_item("Trump announces 50% tariff on semiconductors", kind=Kind.TRUMP)
    noise = make_item("Oil prices little changed in quiet trading")
    pipe, classifier, notifier = _pipeline(settings, storage, [item, noise], {item.title: BIG})

    report = pipe.run_cycle()

    assert report.alerts_sent == 1
    text, silent = notifier.messages[0]
    assert "aranceles" in text and "Nvidia" in text and "baja" in text and not silent
    assert classifier.calls[0][0] is item  # Trump items are assessed first
    assert storage.get_stats("2026-12-10").alerts == 1


def test_same_event_from_other_outlet_is_not_alerted_twice(settings, storage):
    storage.set_kv("initialized", "x")
    first = make_item("US slaps 50% tariffs on imported chips", url="https://a.com/1")
    pipe, _, notifier = _pipeline(settings, storage, [first], {first.title: BIG})
    pipe.run_cycle()

    second = make_item(
        "Chip stocks reel as Washington imposes steep tariffs", url="https://b.com/2"
    )
    pipe.sources = [StaticSource("feed", [second])]
    pipe.classifier = FakeClassifier({second.title: {**BIG, "duplicate_of": "us-chip-tariffs"}})
    pipe.run_cycle()

    assert len(notifier.messages) == 1


def test_within_cycle_duplicates_keep_only_best(settings, storage):
    storage.set_kv("initialized", "x")
    a = make_item("Fed raises rates by 50bp in surprise move", url="https://a.com/1")
    b = make_item("Federal Reserve hikes rates half a point", url="https://b.com/2")
    scores = {
        a.title: {**BIG, "event_key": "fed"},
        b.title: {**BIG, "event_key": "fed", "impact_score": 10},
    }
    pipe, _, _ = _pipeline(settings, storage, [a, b], scores)
    assert pipe.run_cycle().alerts_sent == 1


def test_thresholds_differ_for_trump(settings, storage):
    storage.set_kv("initialized", "x")
    trump = make_item("We will be meeting with President Xi next week on trade", kind=Kind.TRUMP)
    news = make_item("Stocks edge higher ahead of jobs report")
    scores = {
        trump.title: {**BIG, "impact_score": 7, "event_key": "xi-meeting"},
        news.title: {**BIG, "impact_score": 7, "event_key": "stocks-edge"},
    }
    pipe, _, _ = _pipeline(settings, storage, [trump, news], scores)
    assert pipe.run_cycle().alerts_sent == 1  # 7 passes for Trump (>=7), not for news (>=8)


def test_old_items_are_ignored(settings, storage):
    storage.set_kv("initialized", "x")
    old = make_item("Bitcoin crashes 20% overnight", minutes_ago=600)
    pipe, classifier, _ = _pipeline(settings, storage, [old], {old.title: BIG})
    pipe.run_cycle()
    assert classifier.calls == []


def test_llm_failure_retries_next_cycle(settings, storage):
    storage.set_kv("initialized", "x")
    item = make_item("Nvidia plunges after export ban")
    pipe, _, _ = _pipeline(settings, storage, [item], {}, classifier=FakeClassifier({}, fail=True))
    pipe.run_cycle()
    pipe.classifier = FakeClassifier({item.title: BIG})
    assert pipe.run_cycle().alerts_sent == 1


def test_daily_cap_lets_only_tens_through(settings, storage):
    settings.max_alerts_per_day = 1
    storage.set_kv("initialized", "x")
    items = [
        make_item(f"Market shock number {n} hits stocks", url=f"https://x/{n}") for n in range(3)
    ]
    scores = {
        items[0].title: {**BIG, "event_key": "e0"},
        items[1].title: {**BIG, "event_key": "e1"},
        items[2].title: {**BIG, "event_key": "e2", "impact_score": 10},
    }
    pipe, _, _ = _pipeline(settings, storage, items[:1], scores)
    assert pipe.run_cycle().alerts_sent == 1  # uses up today's only slot
    pipe.sources = [StaticSource("feed", items[1:])]
    pipe.classifier.scores = scores
    assert pipe.run_cycle().alerts_sent == 1  # only the 10/10 gets past the cap
    assert storage.get_stats("2026-12-10").alerts == 2


def test_budget_guard_stops_llm_calls(settings, storage):
    settings.daily_llm_budget_usd = 0.0001
    settings.llm_batch_size = 1
    storage.set_kv("initialized", "x")
    items = [
        make_item(f"Oil shock headline {n} for crude markets", url=f"https://x/{n}")
        for n in range(3)
    ]
    pipe, classifier, notifier = _pipeline(settings, storage, items, {})
    pipe.run_cycle()
    assert len(classifier.calls) == 1  # first batch spends the budget, the rest are skipped
    assert any("Presupuesto" in m for m, _ in notifier.messages)
    assert pipe.run_cycle().new == 0  # skipped items are not retried forever


def test_quiet_hours_send_silently(settings, storage):
    settings.quiet_hours = "20-08"  # NOW is 20:15 in Madrid
    storage.set_kv("initialized", "x")
    item = make_item("Nvidia plunges after export ban")
    pipe, _, notifier = _pipeline(settings, storage, [item], {item.title: BIG})
    pipe.run_cycle()
    assert notifier.messages[0][1] is True


def test_failing_source_warns_once_and_recovers(settings, storage):
    storage.set_kv("initialized", "x")
    broken = StaticSource("Broken feed", error=True)
    pipe, _, notifier = _pipeline(settings, storage, [], {}, sources=[broken])
    for _ in range(5):
        pipe.run_cycle()
    warnings = [m for m, _ in notifier.messages if "Broken feed" in m]
    assert len(warnings) == 1
    broken.error = False
    pipe.run_cycle()
    assert "vuelve a funcionar" in notifier.messages[-1][0]


def test_heartbeat_sent_once_per_day(settings, storage):
    settings.heartbeat_hour = 9
    storage.set_kv("initialized", "x")
    storage.add_stats(
        "2026-12-09",
        items_new=120,
        candidates=30,
        alerts=2,
        input_tokens=100_000,
        output_tokens=10_000,
    )
    pipe, _, notifier = _pipeline(settings, storage, [], {})
    pipe.run_cycle()
    pipe.run_cycle()
    beats = [m for m, silent in notifier.messages if "Resumen de ayer" in m]
    assert len(beats) == 1 and "Avisos enviados: 2" in beats[0] and "0.015 $" in beats[0]


def test_settings_quiet_hours_wrap_midnight(settings):
    settings.quiet_hours = "23-07"
    assert settings.is_quiet(23) and settings.is_quiet(3) and not settings.is_quiet(12)


def test_dispatch_ignores_hallucinated_duplicate_keys(settings, storage):
    storage.set_kv("initialized", "x")
    item = make_item("Nvidia plunges after export ban")
    scores = {item.title: {**BIG, "duplicate_of": "never-alerted-event"}}
    pipe, _, _ = _pipeline(settings, storage, [item], scores)
    assert pipe.run_cycle().alerts_sent == 1


def test_recent_alerts_window(settings, storage):
    storage.set_kv("initialized", "x")
    item = make_item("Nvidia plunges after export ban")
    pipe, _, _ = _pipeline(settings, storage, [item], {item.title: BIG})
    pipe.run_cycle()
    assert storage.recent_alerts(NOW - timedelta(hours=1))
    assert not storage.recent_alerts(NOW + timedelta(hours=1))


def test_cross_batch_duplicates_in_one_cycle(settings, storage):
    settings.llm_batch_size = 1
    storage.set_kv("initialized", "x")
    a = make_item("Oil crashes 5% on Iran de-escalation hopes", url="https://a.com/1")
    b = make_item(
        "Crude plunges as Middle East tensions ease", url="https://b.com/2", minutes_ago=6
    )
    scores = {
        a.title: {**BIG, "event_key": "oil-iran-deescalation"},
        b.title: {**BIG, "event_key": "crude-plunge", "duplicate_of": "oil-iran-deescalation"},
    }
    pipe, classifier, _ = _pipeline(settings, storage, [a, b], scores)
    assert pipe.run_cycle().alerts_sent == 1
    # The second batch was told about the first batch's would-be alert.
    assert [r.event_key for r in classifier.recent_seen[1]] == ["oil-iran-deescalation"]
