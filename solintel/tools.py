"""Agent tools. Each tool wraps one or two API calls and returns plain data;
the agent layer is responsible for narrating the plan / observations.
"""

from __future__ import annotations

from typing import Any, Optional

from .client import APIError, CoinGeckoClient, GeckoTerminalClient
from .tokens import Resolved


def market_snapshot(cg: CoinGeckoClient, r: Resolved) -> dict:
    """Price, market cap, volume and % changes for one coin (CoinGecko /coins/markets)."""
    if not r.coin_id:
        raise APIError("no CoinGecko id for this token")
    rows = cg.markets(ids=[r.coin_id], per_page=1)
    if not rows:
        raise APIError(f"no market row for {r.coin_id}")
    m = rows[0]
    return {
        "name": m.get("name"),
        "symbol": (m.get("symbol") or r.symbol).upper(),
        "price": m.get("current_price"),
        "market_cap": m.get("market_cap"),
        "market_cap_rank": m.get("market_cap_rank"),
        "volume_24h": m.get("total_volume"),
        "change_1h": m.get("price_change_percentage_1h_in_currency"),
        "change_24h": m.get("price_change_percentage_24h_in_currency"),
        "change_7d": m.get("price_change_percentage_7d_in_currency"),
        "high_24h": m.get("high_24h"),
        "low_24h": m.get("low_24h"),
        "ath": m.get("ath"),
        "ath_change_pct": m.get("ath_change_percentage"),
        "circulating_supply": m.get("circulating_supply"),
    }


def volume_trend(cg: CoinGeckoClient, r: Resolved) -> dict:
    """Compare the most recent 12h of traded volume with the 12h before it,
    using /coins/{id}/market_chart (hourly points for days=2)."""
    if not r.coin_id:
        raise APIError("no CoinGecko id for this token")
    chart = cg.market_chart(r.coin_id, days=2)
    vols = [v for _, v in chart.get("total_volumes", [])]
    prices = [p for _, p in chart.get("prices", [])]
    out: dict[str, Any] = {"points": len(vols)}
    if len(vols) >= 24:
        recent = sum(vols[-12:]) / 12
        prior = sum(vols[-24:-12]) / 12
        out["vol_recent_12h_avg"] = recent
        out["vol_prior_12h_avg"] = prior
        out["vol_ratio"] = (recent / prior) if prior else None
    if len(prices) >= 13 and prices[-13]:
        out["price_change_12h"] = (prices[-1] / prices[-13] - 1) * 100
    return out


def trending_scan(cg: CoinGeckoClient) -> dict:
    """CoinGecko /search/trending plus top movers inside the Solana ecosystem."""
    data = cg.trending()
    trending = []
    for item in data.get("coins", [])[:10]:
        c = item.get("item", {})
        md = (c.get("data") or {})
        chg = (md.get("price_change_percentage_24h") or {}).get("usd")
        trending.append(
            {
                "name": c.get("name"),
                "symbol": (c.get("symbol") or "").upper(),
                "coin_id": c.get("id"),
                "market_cap_rank": c.get("market_cap_rank"),
                "change_24h": chg,
                "score": c.get("score"),
            }
        )
    movers = cg.markets(category="solana-ecosystem", per_page=100)
    movers = [m for m in movers if m.get("price_change_percentage_24h_in_currency") is not None]
    gainers = sorted(movers, key=lambda m: m["price_change_percentage_24h_in_currency"], reverse=True)[:5]
    losers = sorted(movers, key=lambda m: m["price_change_percentage_24h_in_currency"])[:5]

    def slim(m: dict) -> dict:
        return {
            "name": m.get("name"),
            "symbol": (m.get("symbol") or "").upper(),
            "price": m.get("current_price"),
            "change_24h": m.get("price_change_percentage_24h_in_currency"),
            "volume_24h": m.get("total_volume"),
        }

    return {
        "trending": trending,
        "solana_gainers": [slim(m) for m in gainers],
        "solana_losers": [slim(m) for m in losers],
    }


def _pool_row(p: dict) -> dict:
    a = p.get("attributes", {})
    rel = p.get("relationships", {})
    base = ((rel.get("base_token") or {}).get("data") or {}).get("id", "")
    return {
        "name": a.get("name"),
        "address": a.get("address"),
        "base_token": base.replace("solana_", "") if base else None,
        "created_at": a.get("pool_created_at"),
        "price_usd": a.get("base_token_price_usd"),
        "change_24h": (a.get("price_change_percentage") or {}).get("h24"),
        "volume_24h": (a.get("volume_usd") or {}).get("h24"),
        "reserve_usd": a.get("reserve_in_usd"),
        "txns_24h": sum(
            (a.get("transactions") or {}).get("h24", {}).get(k, 0)
            for k in ("buys", "sells")
        ),
        "buys_24h": (a.get("transactions") or {}).get("h24", {}).get("buys"),
        "sells_24h": (a.get("transactions") or {}).get("h24", {}).get("sells"),
    }


def pool_scan(gt: GeckoTerminalClient, kind: str = "trending") -> list[dict]:
    """Solana pools from GeckoTerminal: 'trending' or 'new', with anomaly flags."""
    raw = gt.trending_pools() if kind == "trending" else gt.new_pools()
    rows = [_pool_row(p) for p in raw.get("data", [])]
    for row in rows:
        flags = []
        vol, res = row.get("volume_24h"), row.get("reserve_usd")
        try:
            if vol and res and float(res) > 0:
                turnover = float(vol) / float(res)
                row["turnover"] = round(turnover, 2)
                if turnover > 3:
                    flags.append("volume is >3x pool liquidity (churn / possible wash)")
                if float(res) < 25_000:
                    flags.append("thin liquidity (<$25k) - high slippage risk")
            if row.get("buys_24h") and row.get("sells_24h"):
                ratio = row["buys_24h"] / max(row["sells_24h"], 1)
                row["buy_sell_ratio"] = round(ratio, 2)
                if ratio > 2:
                    flags.append("buy pressure >2:1")
                elif ratio < 0.5:
                    flags.append("sell pressure >2:1")
        except (TypeError, ValueError):
            pass
        row["flags"] = flags
    return rows


def token_liquidity(gt: GeckoTerminalClient, r: Resolved) -> Optional[dict]:
    """Deepest Solana pool for a token (GeckoTerminal), for liquidity context."""
    if not r.address:
        return None
    raw = gt.token_pools(r.address)
    pools = raw.get("data", [])
    if not pools:
        return None
    top = _pool_row(pools[0])
    top["pool_count_seen"] = len(pools)
    return top


def address_token_info(gt: GeckoTerminalClient, address: str) -> dict:
    """Token info for a bare Solana mint address (GeckoTerminal)."""
    raw = gt.token_info(address)
    a = (raw.get("data") or {}).get("attributes", {})
    return {
        "name": a.get("name"),
        "symbol": (a.get("symbol") or "").upper(),
        "address": a.get("address"),
        "price_usd": a.get("price_usd"),
        "market_cap_usd": a.get("market_cap_usd"),
        "fdv_usd": a.get("fdv_usd"),
        "total_reserve_usd": a.get("total_reserve_in_usd"),
        "volume_24h": (a.get("volume_usd") or {}).get("h24"),
        "change_24h": None,  # not exposed here; pools carry the change
    }
