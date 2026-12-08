"""HTTP clients for CoinGecko and GeckoTerminal.

Key handling (per official CoinGecko docs):
  - COINGECKO_API_KEY set      -> Pro plan:  https://pro-api.coingecko.com/api/v3
                                  header  x-cg-pro-api-key
  - COINGECKO_DEMO_API_KEY set -> Demo plan: https://api.coingecko.com/api/v3
                                  header  x-cg-demo-api-key
  - neither set                -> public endpoints, no header, strict self-throttling

GeckoTerminal's public API (api.geckoterminal.com/api/v2) needs no key and is
used for Solana pool data. CoinGecko's own onchain endpoints are used instead
when a Pro key is present.

All GETs go through a small on-disk cache plus a minimum-interval throttle and
exponential-backoff retries on HTTP 429 / 5xx, so the agent stays polite on
the free tiers.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Optional

import requests

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
CACHE_DIR.mkdir(exist_ok=True)


class APIError(Exception):
    pass


class _Throttler:
    """Enforces a minimum interval between live (non-cached) requests."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        delta = now - self._last
        if delta < self.min_interval:
            time.sleep(self.min_interval - delta)
        self._last = time.monotonic()


def _cache_path(key: str) -> Path:
    return CACHE_DIR / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")


def _cache_get(key: str, ttl: float) -> Optional[Any]:
    p = _cache_path(key)
    if not p.exists():
        return None
    try:
        blob = json.loads(p.read_text())
        if time.time() - blob["ts"] <= ttl:
            return blob["data"]
    except Exception:
        return None
    return None


def _cache_put(key: str, data: Any) -> None:
    try:
        _cache_path(key).write_text(json.dumps({"ts": time.time(), "data": data}))
    except Exception:
        pass


class _BaseClient:
    name = "api"

    def __init__(self, base_url: str, headers: dict, min_interval: float):
        self.base_url = base_url.rstrip("/")
        self.headers = headers
        self.throttler = _Throttler(min_interval)
        self.session = requests.Session()

    def get(self, path: str, params: Optional[dict] = None, ttl: float = 120) -> Any:
        params = params or {}
        url = self.base_url + path
        cache_key = f"{self.name}:{url}:{json.dumps(params, sort_keys=True)}"
        hit = _cache_get(cache_key, ttl)
        if hit is not None:
            return hit

        last_exc: Optional[Exception] = None
        for attempt in range(4):
            self.throttler.wait()
            try:
                resp = self.session.get(
                    url, params=params, headers=self.headers, timeout=25
                )
            except requests.RequestException as exc:  # network hiccup -> retry
                last_exc = exc
                time.sleep(2 ** attempt * 2)
                continue
            if resp.status_code == 200:
                data = resp.json()
                _cache_put(cache_key, data)
                return data
            if resp.status_code in (429, 500, 502, 503, 504):
                retry_after = resp.headers.get("Retry-After")
                delay = (
                    min(float(retry_after), 60)
                    if retry_after and retry_after.isdigit()
                    else 2 ** attempt * 5
                )
                time.sleep(delay)
                last_exc = APIError(f"HTTP {resp.status_code} from {url}")
                continue
            raise APIError(f"HTTP {resp.status_code} from {url}: {resp.text[:200]}")
        raise APIError(f"giving up on {url}: {last_exc}")


class CoinGeckoClient(_BaseClient):
    name = "coingecko"

    def __init__(self):
        pro_key = os.environ.get("COINGECKO_API_KEY", "").strip()
        demo_key = os.environ.get("COINGECKO_DEMO_API_KEY", "").strip()
        if pro_key:
            super().__init__(
                "https://pro-api.coingecko.com/api/v3",
                {"x-cg-pro-api-key": pro_key, "accept": "application/json"},
                min_interval=0.25,
            )
            self.plan = "pro (Analyst)"
        elif demo_key:
            super().__init__(
                "https://api.coingecko.com/api/v3",
                {"x-cg-demo-api-key": demo_key, "accept": "application/json"},
                min_interval=2.0,
            )
            self.plan = "demo"
        else:
            super().__init__(
                "https://api.coingecko.com/api/v3",
                {"accept": "application/json"},
                min_interval=4.0,  # public tier: stay well under the rate limit
            )
            self.plan = "public (no key)"

    # -- typed helpers -----------------------------------------------------
    def ping(self) -> Any:
        return self.get("/ping", ttl=30)

    def search(self, query: str) -> Any:
        return self.get("/search", {"query": query}, ttl=3600)

    def trending(self) -> Any:
        return self.get("/search/trending", ttl=300)

    def markets(self, ids: Optional[list] = None, category: Optional[str] = None,
                order: str = "market_cap_desc", per_page: int = 50) -> Any:
        params: dict = {
            "vs_currency": "usd",
            "order": order,
            "per_page": per_page,
            "page": 1,
            "price_change_percentage": "1h,24h,7d",
            "sparkline": "false",
        }
        if ids:
            params["ids"] = ",".join(ids)
        if category:
            params["category"] = category
        return self.get("/coins/markets", params, ttl=90)

    def coin(self, coin_id: str) -> Any:
        return self.get(
            f"/coins/{coin_id}",
            {
                "localization": "false",
                "tickers": "false",
                "market_data": "true",
                "community_data": "true",
                "developer_data": "false",
            },
            ttl=120,
        )

    def market_chart(self, coin_id: str, days: int = 2) -> Any:
        return self.get(
            f"/coins/{coin_id}/market_chart",
            {"vs_currency": "usd", "days": days},
            ttl=300,
        )


class GeckoTerminalClient(_BaseClient):
    name = "geckoterminal"

    def __init__(self):
        super().__init__(
            "https://api.geckoterminal.com/api/v2",
            {"accept": "application/json"},
            min_interval=2.5,
        )

    def trending_pools(self, network: str = "solana") -> Any:
        return self.get(f"/networks/{network}/trending_pools", ttl=120)

    def new_pools(self, network: str = "solana") -> Any:
        return self.get(f"/networks/{network}/new_pools", ttl=120)

    def token_pools(self, address: str, network: str = "solana") -> Any:
        return self.get(f"/networks/{network}/tokens/{address}/pools", ttl=120)

    def token_info(self, address: str, network: str = "solana") -> Any:
        return self.get(f"/networks/{network}/tokens/{address}", ttl=300)
