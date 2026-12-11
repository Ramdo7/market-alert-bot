from __future__ import annotations

import httpx

from conftest import NOW, make_item
from marketbot.models import Assessment, Kind
from marketbot.notifier import TelegramNotifier, format_alert


def test_format_alert_escapes_html_and_shows_assets():
    item = make_item("Oil <spikes>", kind=Kind.NEWS, minutes_ago=4, publisher="Reuters")
    assessment = Assessment(
        item_id=0,
        impact_score=9,
        event_key="oil",
        headline_es="El petróleo se dispara tras el ataque a un petrolero <Ormuz>",
        summary_es="Irán ataca un petrolero en Ormuz & sube el Brent.",
        assets=[
            {"asset": "OIL", "direction": "up", "confidence": "high"},
            {"asset": "SP500", "direction": "down", "confidence": "medium"},
        ],
    )
    text = format_alert(item, assessment, NOW)
    assert "&lt;Ormuz&gt;" in text and "Ormuz &amp; sube" in text
    assert "Petróleo: 🟢 ▲ sube (confianza alta)" in text
    assert "S&amp;P 500" not in text and "S&P 500: 🔴 ▼ baja" in text
    assert "Impacto 9/10 · Reuters · hace 4 min" in text


def test_telegram_notifier_posts_html_and_handles_rate_limit():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 0}})
        return httpx.Response(200, json={"ok": True})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    TelegramNotifier("TOKEN", "42", http=http).send("<b>hola</b>", silent=True)
    assert len(calls) == 2
    body = calls[-1].read().decode()
    assert '"parse_mode":"HTML"' in body and '"disable_notification":true' in body
