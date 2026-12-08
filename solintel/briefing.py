"""Synthesis: turn raw tool observations into a structured momentum briefing.

The score is deliberately transparent - every point is traceable to one
observed number, and the evidence lines are printed next to the verdict so a
reader can disagree with the weights, not with the data.
"""

from __future__ import annotations

from typing import Any, Optional


# ---------------------------------------------------------------- formatting
def fmt_usd(v: Any, digits: int = 2) -> str:
    if v is None:
        return "n/a"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "n/a"
    if abs(v) >= 1_000_000_000:
        return f"${v / 1e9:,.2f}B"
    if abs(v) >= 1_000_000:
        return f"${v / 1e6:,.2f}M"
    if abs(v) >= 1_000:
        return f"${v / 1e3:,.1f}K"
    if abs(v) >= 1:
        return f"${v:,.{digits}f}"
    if v == 0:
        return "$0.00"
    import math

    decimals = min(12, max(2, -int(math.floor(math.log10(abs(v)))) + 2))
    return f"${v:,.{decimals}f}"


def fmt_pct(v: Any) -> str:
    if v is None:
        return "n/a"
    try:
        return f"{float(v):+.2f}%"
    except (TypeError, ValueError):
        return "n/a"


# ------------------------------------------------------------------- scoring
def _band(value: Optional[float], cuts: list[tuple[float, int]]) -> int:
    if value is None:
        return 0
    for threshold, points in cuts:
        if value >= threshold:
            return points
    return 0


def momentum_score(snap: dict, trend: dict, in_trending: bool,
                   liquidity: Optional[dict]) -> tuple[int, list[str], list[str]]:
    """Return (score, evidence lines, risk flags). Score range roughly -8..+9."""
    score = 0
    evidence: list[str] = []
    risks: list[str] = []

    c24 = snap.get("change_24h")
    pts = _band(c24, [(15, 3), (7, 2), (3, 1), (-3, 0), (-7, -1), (-15, -2)])
    if c24 is not None and c24 < -15:
        pts = -3
    score += pts
    evidence.append(f"24h price change {fmt_pct(c24)} -> {pts:+d}")

    c7 = snap.get("change_7d")
    pts = _band(c7, [(30, 2), (10, 1), (-10, 0), (-25, -1)])
    if c7 is not None and c7 < -25:
        pts = -2
    score += pts
    evidence.append(f"7d price change {fmt_pct(c7)} -> {pts:+d}")

    ratio = trend.get("vol_ratio")
    pts = _band(ratio, [(1.8, 2), (1.25, 1), (0.8, 0), (0.55, -1)])
    if ratio is not None and ratio < 0.55:
        pts = -2
    score += pts
    if ratio is not None:
        evidence.append(
            f"volume momentum: last-12h avg volume is {ratio:.2f}x the prior 12h -> {pts:+d}"
        )
    else:
        evidence.append("volume momentum: not enough history -> +0")

    c12 = trend.get("price_change_12h")
    pts = _band(c12, [(6, 1), (-6, 0)])
    if c12 is not None and c12 < -6:
        pts = -1
    score += pts
    if c12 is not None:
        evidence.append(f"12h price drift {fmt_pct(c12)} -> {pts:+d}")

    if in_trending:
        score += 1
        evidence.append("appears in CoinGecko trending search (social heat) -> +1")

    if liquidity:
        reserve = liquidity.get("reserve_usd")
        try:
            reserve_f = float(reserve) if reserve is not None else None
        except (TypeError, ValueError):
            reserve_f = None
        if reserve_f is not None and reserve_f < 50_000:
            risks.append(
                f"deepest Solana pool holds only {fmt_usd(reserve_f)} - thin liquidity, "
                "expect heavy slippage"
            )
        elif reserve_f is not None:
            evidence.append(f"deepest Solana pool liquidity {fmt_usd(reserve_f)} (healthy)")
    ath_drop = snap.get("ath_change_pct")
    if ath_drop is not None and ath_drop < -70:
        risks.append(f"still {fmt_pct(ath_drop)} below its all-time high - deep drawdown zone")
    return score, evidence, risks


def verdict_for(score: int) -> str:
    if score >= 4:
        return "PUMPING - strong upward momentum"
    if score >= 2:
        return "LEANING BULLISH - momentum building"
    if score <= -4:
        return "DUMPING - strong downward momentum"
    if score <= -2:
        return "LEANING BEARISH - momentum fading"
    return "SIDEWAYS - no clear momentum"


# ------------------------------------------------------------------ rendering
def render_briefing(r, snap: dict, trend: dict, in_trending: bool,
                    liquidity: Optional[dict], score: int,
                    evidence: list[str], risks: list[str]) -> str:
    lines = []
    title = f"{snap.get('name') or r.name} ({snap.get('symbol') or r.symbol})"
    lines.append(f"== MOMENTUM BRIEFING: {title} ==")
    lines.append(
        f"Price {fmt_usd(snap.get('price'), 6)} | 24h {fmt_pct(snap.get('change_24h'))} | "
        f"7d {fmt_pct(snap.get('change_7d'))} | 1h {fmt_pct(snap.get('change_1h'))}"
    )
    lines.append(
        f"Market cap {fmt_usd(snap.get('market_cap'))} (rank #{snap.get('market_cap_rank')}) | "
        f"24h volume {fmt_usd(snap.get('volume_24h'))}"
    )
    lines.append(
        f"24h range {fmt_usd(snap.get('low_24h'), 6)} - {fmt_usd(snap.get('high_24h'), 6)} | "
        f"ATH {fmt_usd(snap.get('ath'), 6)} ({fmt_pct(snap.get('ath_change_pct'))})"
    )
    if liquidity:
        lines.append(
            f"Top Solana pool: {liquidity.get('name')} reserve {fmt_usd(liquidity.get('reserve_usd'))}, "
            f"24h vol {fmt_usd(liquidity.get('volume_24h'))}, {liquidity.get('txns_24h')} txns"
        )
    lines.append(f"Trending on CoinGecko right now: {'yes' if in_trending else 'no'}")
    lines.append("")
    lines.append("Evidence (each line feeds the score):")
    for e in evidence:
        lines.append(f"  - {e}")
    if risks:
        lines.append("Risk flags:")
        for rsk in risks:
            lines.append(f"  ! {rsk}")
    lines.append("")
    lines.append(f"[VERDICT] score={score:+d} -> {verdict_for(score)}")
    lines.append("Not financial advice. Data by CoinGecko API / GeckoTerminal.")
    return "\n".join(lines)


def render_price(r, snap: dict) -> str:
    return (
        f"{snap.get('name') or r.name} ({snap.get('symbol') or r.symbol}): "
        f"{fmt_usd(snap.get('price'), 6)} | 24h {fmt_pct(snap.get('change_24h'))} | "
        f"7d {fmt_pct(snap.get('change_7d'))} | mcap {fmt_usd(snap.get('market_cap'))} | "
        f"24h vol {fmt_usd(snap.get('volume_24h'))}\nData by CoinGecko API."
    )


def render_trending(data: dict) -> str:
    lines = ["== TRENDING ON COINGECKO (search) =="]
    for t in data["trending"]:
        lines.append(
            f"  #{t['score'] + 1:<2} {t['symbol']:<10} {t['name'] or '':<24} "
            f"mcap rank {t['market_cap_rank']} | 24h {fmt_pct(t['change_24h'])}"
        )
    lines.append("")
    lines.append("== SOLANA ECOSYSTEM: TOP 24H GAINERS ==")
    for m in data["solana_gainers"]:
        lines.append(
            f"  {m['symbol']:<10} {fmt_usd(m['price'], 6):>14} | 24h {fmt_pct(m['change_24h'])} | "
            f"vol {fmt_usd(m['volume_24h'])}"
        )
    lines.append("== SOLANA ECOSYSTEM: TOP 24H LOSERS ==")
    for m in data["solana_losers"]:
        lines.append(
            f"  {m['symbol']:<10} {fmt_usd(m['price'], 6):>14} | 24h {fmt_pct(m['change_24h'])} | "
            f"vol {fmt_usd(m['volume_24h'])}"
        )
    lines.append("Data by CoinGecko API.")
    return "\n".join(lines)


def render_pools(rows: list[dict], kind: str) -> str:
    title = "TRENDING" if kind == "trending" else "NEW"
    lines = [f"== {title} SOLANA POOLS (GeckoTerminal) =="]
    for i, p in enumerate(rows[:10], 1):
        lines.append(
            f"  {i:>2}. {p.get('name') or '?':<28} price {fmt_usd(p.get('price_usd'), 8)} | "
            f"24h {fmt_pct(p.get('change_24h'))} | vol {fmt_usd(p.get('volume_24h'))} | "
            f"liquidity {fmt_usd(p.get('reserve_usd'))} | txns {p.get('txns_24h')}"
        )
        if p.get("created_at"):
            lines.append(f"      created {p['created_at']}")
        for f in p.get("flags", []):
            lines.append(f"      ! {f}")
    lines.append("Data by GeckoTerminal (CoinGecko onchain data).")
    return "\n".join(lines)
