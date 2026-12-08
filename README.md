# solintel — Solana Token Intelligence Agent

> Built for the **Long Tail Hackathon · AI Agents with CoinGecko Data** track (Superteam Earn).
> Data by [CoinGecko API](https://www.coingecko.com/en/api). Not financial advice.

## The problem

Solana's long tail moves fast and lies loud. A token can be "pumping" on social
media while its volume is fading and its deepest pool holds $3k of liquidity.
Checking that by hand means juggling five tabs (price chart, trending list,
DEX pools, volume history) for every token, every time.

**solintel** collapses that into one question. You ask in plain language —
*"is BONK pumping or dumping today?"* — and the agent **plans** which API calls
it needs, **executes them one by one** (printing the full reasoning chain),
and **synthesises a structured momentum briefing** where every point of the
score is traceable to an observed number.

## What it does

| Ask | The agent runs |
| --- | --- |
| `is $TOKEN pumping or dumping today?` | resolve → market snapshot → volume-trend analysis → trending check → pool liquidity → scored verdict |
| `price of SOL` | resolve → one market snapshot |
| `what is trending?` | CoinGecko trending search + Solana-ecosystem top gainers/losers |
| `show trending pools` / `any new pools?` | Solana pool scan (GeckoTerminal) with anomaly flags: volume ≫ liquidity, thin pools, buy/sell pressure skew |
| `<a Solana mint address>` | onchain briefing for long-tail tokens that have no CoinGecko listing |

The momentum score (roughly −8…+9) combines 24h / 7d price change, a
volume-momentum ratio (last-12h average volume vs the prior 12h, computed from
`/market_chart`), 12h price drift, trending-search presence, and pool
liquidity — plus explicit risk flags (thin liquidity, deep drawdown from ATH).
Verdicts: `PUMPING`, `LEANING BULLISH`, `SIDEWAYS`, `LEANING BEARISH`,
`DUMPING`.

## Architecture

```mermaid
flowchart LR
    U[User question<br/>CLI one-shot or REPL] --> P[Planner<br/>intent + token extraction]
    P --> A[Agent executor<br/>prints PLAN / TOOL / OBSERVE]
    A --> T[Tools]
    T --> CG[(CoinGecko API<br/>/coins/markets · /search/trending<br/>/coins/id/market_chart · /search)]
    T --> GT[(GeckoTerminal API<br/>Solana trending / new pools<br/>token pools & info)]
    CG --> C[Client layer<br/>key switching · disk cache<br/>throttle · 429 backoff]
    GT --> C
    C --> S[Synthesis<br/>momentum score + evidence]
    S --> V[Structured briefing<br/>+ VERDICT]
```

Unlike a dashboard, the deliverable is the **reasoning trace itself**: every
run shows the plan, each tool call with its endpoint, each observation, and
the evidence lines that produced the verdict — easy to audit, easy to record
as a walkthrough.

## CoinGecko endpoints used

| Endpoint | Used for | Plan |
| --- | --- | --- |
| `GET /api/v3/ping` | connectivity check | public |
| `GET /api/v3/search` | resolving symbols/names to coin ids | public |
| `GET /api/v3/search/trending` | trending coins + social-heat signal | public |
| `GET /api/v3/coins/markets` (`ids`, `category=solana-ecosystem`) | price / mcap / volume / 1h·24h·7d changes, ecosystem movers | public |
| `GET /api/v3/coins/{id}/market_chart` | 48h volume series → volume-momentum ratio | public |
| `GET /api/v3/onchain/...` *(via GeckoTerminal public API equivalents)* | Solana trending/new pools, per-token pool liquidity, mint-address token info | public (GT) |

**API key handling** (per official docs):

- `COINGECKO_API_KEY` set → Analyst/Pro: base `https://pro-api.coingecko.com/api/v3`, header `x-cg-pro-api-key`
- `COINGECKO_DEMO_API_KEY` set → Demo: base `https://api.coingecko.com/api/v3`, header `x-cg-demo-api-key`
- neither → public endpoints, no header; the client self-throttles (≥4s between
  live calls), caches responses on disk, and backs off exponentially on 429s.

Keys are read from the environment only — never commit one. See `env.example`.

## Quick start

```bash
git clone <this repo> && cd longtail-agent
pip install -r requirements.txt        # only dependency: requests

python agent.py "price of SOL"
python agent.py "is BONK pumping or dumping today?"
python agent.py "what is trending?"
python agent.py "any new pools?"
python agent.py                        # interactive REPL

# optional: use your Analyst key (free for Long Tail builders until 31 Dec)
export COINGECKO_API_KEY=<your key>
```

## Example walkthrough (real run, public tier, 2026-12-08)

```text
$ python agent.py "is BONK pumping or dumping today?"
[solintel] CoinGecko plan: public (no key)
[PLAN] intent=briefing target=BONK steps: resolve_token -> market_snapshot -> volume_trend -> trending_check -> token_liquidity -> score_and_brief
[TOOL] resolve_token('BONK')
[OBSERVE] resolved -> symbol=BONK coin_id=bonk mint=DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
[TOOL] market_snapshot(coin_id=bonk)  [GET /coins/markets]
[OBSERVE] price=$0.00000195 24h=+0.35% 7d=-12.25% vol24h=$20.36M
[TOOL] volume_trend(coin_id=bonk)  [GET /coins/{id}/market_chart days=2]
[OBSERVE] vol_ratio(last12h/prior12h)=0.91 price_12h=+1.20%
[TOOL] trending_check()  [GET /search/trending]
[OBSERVE] in_trending=False
[TOOL] token_liquidity(mint=DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263)  [GeckoTerminal token pools]
[OBSERVE] top pool Bonk / SOL reserve=$188.7K
[TOOL] score_and_brief(evidence -> momentum score)
== MOMENTUM BRIEFING: Bonk (BONK) ==
Price $0.00000195 | 24h +0.35% | 7d -12.25% | 1h +0.45%
Market cap $171.40M (rank #155) | 24h volume $20.36M
24h range $0.00000191 - $0.00000202 | ATH $0.0000582 (-96.65%)
Top Solana pool: Bonk / SOL reserve $188.7K, 24h vol $409.9K, 14549 txns
Trending on CoinGecko right now: no

Evidence (each line feeds the score):
  - 24h price change +0.35% -> +0
  - 7d price change -12.25% -> -1
  - volume momentum: last-12h avg volume is 0.91x the prior 12h -> +0
  - 12h price drift +1.20% -> +0
  - deepest Solana pool liquidity $188.7K (healthy)
Risk flags:
  ! still -96.65% below its all-time high - deep drawdown zone

[VERDICT] score=-1 -> SIDEWAYS - no clear momentum
Not financial advice. Data by CoinGecko API / GeckoTerminal.
```

More captured runs live in [`examples/`](examples/): price snapshot
(`01_price_sol.txt`), trending scan (`03_trending.txt`), new-pool anomaly scan
(`04_new_pools.txt`), and a mint-address onchain briefing
(`05_address_popcat.txt`).

## Live demo

`demo/index.html` is a zero-build static page that reproduces a momentum
briefing in the browser using the public CoinGecko API (handy for judges who
won't run Python). To publish it on GitHub Pages:

1. Push this repo to GitHub.
2. Repo **Settings → Pages → Build and deployment → Deploy from a branch**,
   pick your branch and the `/demo` folder (or copy `demo/index.html` to the
   repo root / `docs/` if your Pages setup prefers it).
3. Open the generated `*.github.io` URL, click a token, get a live briefing.

> Note: the demo uses the keyless public tier from the visitor's browser, so
> it inherits the public rate limit — the CLI with an Analyst key is the full
> experience.

## Tech stack

- Python 3.12, single dependency: `requests`
- CoinGecko API (market data, trending, search) + GeckoTerminal public API
  (CoinGecko's onchain data network) for Solana pools
- Disk-backed response cache + client-side throttling/backoff for polite
  free-tier usage
- Vanilla HTML/JS for the static demo (no build step)

## Project layout

```text
agent.py            CLI entry point: one-shot questions + REPL
solintel/
  client.py         CoinGecko / GeckoTerminal clients (keys, cache, backoff)
  tokens.py         symbol / name / mint-address resolution
  planner.py        rule-based intent planner (question -> tool plan)
  tools.py          one function per agent tool
  briefing.py       momentum scoring + report rendering
demo/index.html     static live demo (GitHub Pages ready)
examples/           captured real runs
```

## Roadmap / known limits

- With an Analyst key the client automatically upgrades to the Pro base URL;
  CoinGecko's native `/onchain` endpoints can then replace the GeckoTerminal
  fallback one-for-one (same data family).
- The planner is rule-based by design (deterministic, reproducible traces);
  an LLM front-end could map freer phrasing onto the same plan schema.
- Scores are a transparent heuristic, not a prediction. Not financial advice.
