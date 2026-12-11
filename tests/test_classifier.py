from __future__ import annotations

from types import SimpleNamespace

from conftest import NOW, make_item
from marketbot.classifier import (
    TOOL_NAME,
    AnthropicClassifier,
    build_user_message,
    parse_assessments,
)
from marketbot.models import Asset, RecentAlert


def test_parse_assessments_drops_bad_entries_and_unknown_assets():
    payload = {
        "assessments": [
            {
                "item_id": 0,
                "impact_score": 9,
                "event_key": "a",
                "reason": "r",
                "assets": [
                    {"asset": "NVDA", "direction": "down", "confidence": "high"},
                    {"asset": "TSLA", "direction": "down", "confidence": "high"},
                ],
            },
            {"item_id": 1, "impact_score": 42, "event_key": "b", "reason": "out of range"},
            {"item_id": 7, "impact_score": 5, "event_key": "c", "reason": "unknown item"},
        ]
    }
    parsed = parse_assessments(payload, n_items=2)
    assert list(parsed) == [0]
    assert [a.asset for a in parsed[0].assets] == [Asset.NVDA]


def test_user_message_contains_recent_alerts_and_escapes_item_text():
    items = [make_item('Oil <surges> after "attack" on tanker')]
    recent = [RecentAlert("opec-cut-2026-12", "La OPEP+ recorta la producción", NOW)]
    msg = build_user_message(items, recent, NOW)
    assert "[opec-cut-2026-12]" in msg
    assert "&lt;surges&gt;" in msg and '<item id="0"' in msg


def test_anthropic_classifier_reads_tool_call():
    tool_input = {
        "assessments": [{"item_id": 0, "impact_score": 8, "event_key": "x", "reason": "r"}]
    }
    fake_message = SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", name=TOOL_NAME, input=tool_input)],
        usage=SimpleNamespace(input_tokens=1234, output_tokens=56),
        stop_reason="tool_use",
    )
    calls = []

    class FakeMessages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return fake_message

    client = SimpleNamespace(messages=FakeMessages())
    classifier = AnthropicClassifier("key", "claude-haiku-5-5", client=client)  # type: ignore[arg-type]
    result = classifier.assess([make_item("Fed hikes rates")], [])

    assert result.assessments[0].impact_score == 8
    assert (result.input_tokens, result.output_tokens) == (1234, 56)
    assert calls[0]["tool_choice"] == {"type": "tool", "name": TOOL_NAME}
