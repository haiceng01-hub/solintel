"""A tiny rule-based planner.

The agent does not fire one API call per question: it first classifies the
intent, resolves the token(s) involved, and writes an explicit plan (a list of
tool steps). The executor then runs the plan step by step, printing each tool
call and observation before the final synthesis. This keeps the reasoning
chain visible - and reproducible in a terminal walkthrough.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .tokens import extract_mentions

INTENT_TRENDING = "trending"
INTENT_POOLS_TRENDING = "pools_trending"
INTENT_POOLS_NEW = "pools_new"
INTENT_PRICE = "price"
INTENT_BRIEFING = "briefing"
INTENT_HELP = "help"


@dataclass
class Plan:
    intent: str
    mentions: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    raw_query: str = ""

    def describe(self) -> str:
        steps = " -> ".join(self.steps) if self.steps else "(no tools needed)"
        target = ", ".join(self.mentions) if self.mentions else "-"
        return f"intent={self.intent} target={target} steps: {steps}"


def plan_query(query: str) -> Plan:
    q = query.lower()
    mentions = extract_mentions(query)

    if re.search(r"\b(help|commands|what can you do)\b", q):
        return Plan(INTENT_HELP, raw_query=query)

    if re.search(r"new\s+(pool|pair|token)", q) or "刚上线" in query or "新池" in query:
        return Plan(
            INTENT_POOLS_NEW,
            mentions,
            ["pool_scan(kind=new)", "flag_anomalies", "summarize"],
            query,
        )
    if re.search(r"\b(pool|pools|pair|liquidity)\b", q) or "池子" in query:
        return Plan(
            INTENT_POOLS_TRENDING,
            mentions,
            ["pool_scan(kind=trending)", "flag_anomalies", "summarize"],
            query,
        )
    if re.search(r"\b(trend|trending|hot|popular|top movers)\b", q) or "热门" in query or "趋势" in query:
        return Plan(
            INTENT_TRENDING,
            mentions,
            ["trending_scan", "summarize"],
            query,
        )
    if re.search(r"\b(price|多少钱|价格|报价)\b", q) and mentions:
        return Plan(
            INTENT_PRICE,
            mentions,
            ["resolve_token", "market_snapshot", "summarize"],
            query,
        )
    if mentions:
        # Default for any token question ("is X pumping or dumping?",
        # "momentum on X", "tell me about X"): the full briefing pipeline.
        return Plan(
            INTENT_BRIEFING,
            mentions,
            [
                "resolve_token",
                "market_snapshot",
                "volume_trend",
                "trending_check",
                "token_liquidity",
                "score_and_brief",
            ],
            query,
        )
    return Plan(INTENT_HELP, raw_query=query)
