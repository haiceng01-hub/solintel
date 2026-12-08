#!/usr/bin/env python3
"""solintel - Solana Token Intelligence Agent.

Ask market questions in plain language; the agent plans which CoinGecko /
GeckoTerminal calls it needs, runs them one by one (printing the whole
reasoning chain), then synthesises a structured answer.

Usage:
    python agent.py "is BONK pumping or dumping today?"
    python agent.py "what is trending on solana?"
    python agent.py "show me new pools"
    python agent.py "price of SOL"
    python agent.py            # interactive REPL

Data by CoinGecko API. Not financial advice.
"""

from __future__ import annotations

import sys

from solintel import briefing as B
from solintel import planner as P
from solintel import tokens as T
from solintel import tools
from solintel.client import APIError, CoinGeckoClient, GeckoTerminalClient


class Agent:
    def __init__(self):
        self.cg = CoinGeckoClient()
        self.gt = GeckoTerminalClient()

    # ------------------------------------------------------------ narration
    @staticmethod
    def _plan(msg: str) -> None:
        print(f"[PLAN] {msg}")

    @staticmethod
    def _tool(msg: str) -> None:
        print(f"[TOOL] {msg}")

    @staticmethod
    def _observe(msg: str) -> None:
        print(f"[OBSERVE] {msg}")

    # ------------------------------------------------------------- executors
    def run(self, query: str) -> str:
        plan = P.plan_query(query)
        self._plan(plan.describe())
        handler = {
            P.INTENT_PRICE: self._do_price,
            P.INTENT_BRIEFING: self._do_briefing,
            P.INTENT_TRENDING: self._do_trending,
            P.INTENT_POOLS_TRENDING: lambda pl: self._do_pools(pl, "trending"),
            P.INTENT_POOLS_NEW: lambda pl: self._do_pools(pl, "new"),
        }.get(plan.intent)
        if handler is None:
            return self._help()
        try:
            return handler(plan)
        except APIError as exc:
            return f"[ERROR] {exc}\nThe public CoinGecko tier is rate-limited; retry in a minute or set COINGECKO_API_KEY."

    def _resolve_first(self, plan: P.Plan):
        mention = plan.mentions[0]
        self._tool(f"resolve_token({mention!r})")
        r = T.resolve(mention, self.cg)
        if r is None:
            self._observe(f"could not resolve {mention!r} to a known token")
            return None
        self._observe(
            f"resolved -> symbol={r.symbol} coin_id={r.coin_id} mint={r.address}"
        )
        return r

    def _do_price(self, plan: P.Plan) -> str:
        r = self._resolve_first(plan)
        if r is None:
            return f"Sorry, I could not find token {plan.mentions[0]!r}."
        self._tool(f"market_snapshot(coin_id={r.coin_id})  [GET /coins/markets]")
        snap = tools.market_snapshot(self.cg, r)
        self._observe(
            f"price={B.fmt_usd(snap['price'], 6)} 24h={B.fmt_pct(snap['change_24h'])} "
            f"mcap={B.fmt_usd(snap['market_cap'])}"
        )
        return B.render_price(r, snap)

    def _do_briefing(self, plan: P.Plan) -> str:
        r = self._resolve_first(plan)
        if r is None:
            return f"Sorry, I could not find token {plan.mentions[0]!r}."

        if r.coin_id is None and r.address:
            return self._briefing_for_address(r)

        self._tool(f"market_snapshot(coin_id={r.coin_id})  [GET /coins/markets]")
        snap = tools.market_snapshot(self.cg, r)
        self._observe(
            f"price={B.fmt_usd(snap['price'], 6)} 24h={B.fmt_pct(snap['change_24h'])} "
            f"7d={B.fmt_pct(snap['change_7d'])} vol24h={B.fmt_usd(snap['volume_24h'])}"
        )

        self._tool(f"volume_trend(coin_id={r.coin_id})  [GET /coins/{{id}}/market_chart days=2]")
        try:
            trend = tools.volume_trend(self.cg, r)
            self._observe(
                f"vol_ratio(last12h/prior12h)={trend.get('vol_ratio')} "
                f"price_12h={B.fmt_pct(trend.get('price_change_12h'))}"
            )
        except APIError as exc:
            trend = {}
            self._observe(f"volume_trend unavailable ({exc}); continuing without it")

        self._tool("trending_check()  [GET /search/trending]")
        in_trending = False
        try:
            tdata = self.cg.trending()
            ids = {c.get("item", {}).get("id") for c in tdata.get("coins", [])}
            in_trending = r.coin_id in ids
            self._observe(f"in_trending={in_trending}")
        except APIError as exc:
            self._observe(f"trending_check unavailable ({exc})")

        self._tool(f"token_liquidity(mint={r.address})  [GeckoTerminal token pools]")
        liquidity = None
        if r.address:
            try:
                liquidity = tools.token_liquidity(self.gt, r)
                if liquidity:
                    self._observe(
                        f"top pool {liquidity.get('name')} reserve="
                        f"{B.fmt_usd(liquidity.get('reserve_usd'))}"
                    )
                else:
                    self._observe("no Solana pools found for this mint")
            except APIError as exc:
                self._observe(f"liquidity check unavailable ({exc})")

        self._tool("score_and_brief(evidence -> momentum score)")
        score, evidence, risks = B.momentum_score(snap, trend, in_trending, liquidity)
        return B.render_briefing(r, snap, trend, in_trending, liquidity, score, evidence, risks)

    def _briefing_for_address(self, r) -> str:
        """Briefing for a bare mint address with no CoinGecko id (long-tail tokens)."""
        self._tool(f"address_token_info({r.address})  [GeckoTerminal token]")
        info = tools.address_token_info(self.gt, r.address)
        self._observe(
            f"{info.get('name')} ({info.get('symbol')}) price={B.fmt_usd(info.get('price_usd'), 8)} "
            f"mcap={B.fmt_usd(info.get('market_cap_usd'))}"
        )
        self._tool(f"token_liquidity(mint={r.address})  [GeckoTerminal token pools]")
        liq = tools.token_liquidity(self.gt, r)
        lines = [f"== ONCHAIN BRIEFING: {info.get('name')} ({info.get('symbol')}) =="]
        lines.append(
            f"Price {B.fmt_usd(info.get('price_usd'), 8)} | mcap {B.fmt_usd(info.get('market_cap_usd'))} | "
            f"FDV {B.fmt_usd(info.get('fdv_usd'))} | 24h volume {B.fmt_usd(info.get('volume_24h'))} | "
            f"total pool reserve {B.fmt_usd(info.get('total_reserve_usd'))}"
        )
        if liq:
            lines.append(
                f"Top pool {liq.get('name')}: 24h {B.fmt_pct(liq.get('change_24h'))}, "
                f"vol {B.fmt_usd(liq.get('volume_24h'))}, reserve {B.fmt_usd(liq.get('reserve_usd'))}, "
                f"txns {liq.get('txns_24h')}"
            )
            for f in liq.get("flags", []):
                lines.append(f"  ! {f}")
        lines.append(
            "[VERDICT] Long-tail token with no CoinGecko listing - trade with extreme care; "
            "verify the mint address and liquidity before any action."
        )
        lines.append("Not financial advice. Data by GeckoTerminal (CoinGecko onchain data).")
        return "\n".join(lines)

    def _do_trending(self, plan: P.Plan) -> str:
        self._tool("trending_scan()  [GET /search/trending + /coins/markets?category=solana-ecosystem]")
        data = tools.trending_scan(self.cg)
        self._observe(
            f"{len(data['trending'])} trending coins, "
            f"{len(data['solana_gainers'])} solana gainers, {len(data['solana_losers'])} losers"
        )
        return B.render_trending(data)

    def _do_pools(self, plan: P.Plan, kind: str) -> str:
        self._tool(f"pool_scan(kind={kind})  [GeckoTerminal /networks/solana/{kind}_pools]")
        rows = tools.pool_scan(self.gt, kind)
        flagged = sum(1 for r in rows if r.get("flags"))
        self._observe(f"{len(rows)} pools returned, {flagged} with anomaly flags")
        return B.render_pools(rows, kind)

    @staticmethod
    def _help() -> str:
        return (
            "Try questions like:\n"
            '  "is BONK pumping or dumping today?"   - full momentum briefing\n'
            '  "price of SOL"                          - quick price snapshot\n'
            '  "what is trending?"                     - CoinGecko trending + Solana movers\n'
            '  "show trending pools"                   - hot Solana DEX pools with anomaly flags\n'
            '  "any new pools?"                        - freshly created Solana pools\n'
            '  "<solana mint address>"                 - onchain briefing for long-tail tokens\n'
            "Data by CoinGecko API."
        )


def repl(agent: Agent) -> None:
    print("solintel REPL - ask about Solana tokens ('exit' to quit). Data by CoinGecko API.")
    while True:
        try:
            q = input("solintel> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            continue
        if q.lower() in ("exit", "quit", ":q"):
            break
        print(agent.run(q))
        print()


def main(argv: list[str]) -> int:
    agent = Agent()
    print(f"[solintel] CoinGecko plan: {agent.cg.plan}")
    if len(argv) > 1:
        print(agent.run(" ".join(argv[1:])))
        return 0
    repl(agent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
