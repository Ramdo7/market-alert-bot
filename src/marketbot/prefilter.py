"""Cheap keyword pre-filter that runs before the LLM.

Its job is not to decide what is important (the LLM does that) but to throw
away items that obviously are not market news -- personal-finance columns,
lifestyle, sport -- so we pay for fewer tokens. It is deliberately permissive.
"""

from __future__ import annotations

import re

from marketbot.models import Kind, NewsItem

RELEVANT_TERMS = [
    # tracked assets and close proxies
    r"s&p",
    r"s&p 500",
    r"nasdaq",
    r"dow",
    r"wall street",
    r"stocks?",
    r"stock market",
    r"futures",
    r"equit(y|ies)",
    r"emerging markets?",
    r"msci",
    r"china",
    r"chinese",
    r"yuan",
    r"india",
    r"brazil",
    r"taiwan",
    r"nvidia",
    r"nvda",
    r"anthropic",
    r"claude",
    r"openai",
    r"ai chips?",
    r"semiconductors?",
    r"chipmakers?",
    r"export controls?",
    r"tsmc",
    r"oil",
    r"crude",
    r"brent",
    r"wti",
    r"opec\+?",
    r"saudi",
    r"natural gas",
    r"refiner(y|ies)",
    r"bitcoin",
    r"btc",
    r"crypto",
    r"cryptocurrenc(y|ies)",
    r"stablecoins?",
    r"etfs?",
    # macro and policy
    r"fed",
    r"federal reserve",
    r"fomc",
    r"central bank",
    r"ecb",
    r"interest rates?",
    r"rate (cut|hike)s?",
    r"inflation",
    r"cpi",
    r"pce",
    r"jobs report",
    r"payrolls",
    r"unemployment",
    r"gdp",
    r"recession",
    r"treasur(y|ies)",
    r"yields?",
    r"bonds?",
    r"tariffs?",
    r"trade (war|deal)",
    r"sanctions?",
    r"embargo",
    r"executive order",
    r"white house",
    r"trump",
    r"shutdown",
    r"debt ceiling",
    r"default",
    r"sec",
    # geopolitics
    r"war",
    r"missiles?",
    r"invasion",
    r"ceasefire",
    r"strikes?",
    r"attack",
    r"iran",
    r"russia",
    r"ukraine",
    r"israel",
    r"hormuz",
    r"red sea",
    # market moves and corporate events
    r"crash(es)?",
    r"plunges?",
    r"tumbles?",
    r"soars?",
    r"surges?",
    r"sell-?off",
    r"halt(ed)?",
    r"bankruptcy",
    r"hack(ed)?",
    r"exploit",
    r"earnings",
    r"guidance",
    r"downgrades?",
    r"acquisitions?",
    r"merger",
    r"ipo",
    r"antitrust",
    r"ban(s|ned)?",
]

# Formats that are almost never breaking news.
NOISE_PATTERNS = [
    r"^(opinion|commentary|podcast|video|watch|quiz|live updates?)\s*[:|-]",
    r"\b(should i|should you|how to|ways to|what to know before|here's why you)\b",
    r"\b(my (wife|husband|parents|sister|brother|mother|father)|i'?m \d{2})\b",
    r"\b(moneyist|retirement plan|credit card offer|mortgage rates today|best .+ to buy)\b",
]

_RELEVANT_RE = re.compile(r"\b(" + "|".join(RELEVANT_TERMS) + r")\b", re.IGNORECASE)
_NOISE_RE = re.compile("|".join(NOISE_PATTERNS), re.IGNORECASE)


def is_candidate(item: NewsItem) -> bool:
    """True if the item should be sent to the LLM for scoring."""
    if item.kind in (Kind.TRUMP, Kind.OFFICIAL):
        # Few items, high prior of mattering: let the LLM judge all of them.
        return bool(item.title.strip())
    if _NOISE_RE.search(item.title):
        return False
    return _RELEVANT_RE.search(f"{item.title} {item.summary[:300]}") is not None
