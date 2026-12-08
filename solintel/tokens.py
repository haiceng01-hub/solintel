"""Token resolution: turn what the user typed ($BONK, 'bonk', a mint address)
into a CoinGecko coin id and/or a Solana mint address.

A small built-in map covers the Solana staples so common queries cost zero API
calls; anything else falls back to CoinGecko /search.
"""

from __future__ import annotations

import re
from typing import Optional

from .client import CoinGeckoClient

# symbol -> (coingecko_id, solana_mint_address)
KNOWN: dict[str, tuple[str, str]] = {
    "SOL": ("solana", "So11111111111111111111111111111111111111112"),
    "USDC": ("usd-coin", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"),
    "USDT": ("tether", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"),
    "BONK": ("bonk", "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"),
    "WIF": ("dogwifcoin", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"),
    "JUP": ("jupiter-exchange-solana", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"),
    "PYTH": ("pyth-network", "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3"),
    "JTO": ("jito-governance-token", "jtojtomepa8beP8AuQc6eXt5FriJwfFMwQx2v2f9mCL"),
    "RAY": ("raydium", "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6P"),
    "ORCA": ("orca", "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE"),
    "MSOL": ("marinade-staked-sol", "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So"),
    "HNT": ("helium", "hntyVP6YFm1Hg25TN9WGLqM12b8TQmcknKrdu1oxWux"),
    "RENDER": ("render-token", "rndrizKT3MK1iimdxRdWabcF7Zg7AR5T4nud4EkHBof"),
    "POPCAT": ("popcat", "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"),
    "MEW": ("cat-in-a-dogs-world", "MEW1gQWJ3nEXg2qgERiKu7FAFj79PHvQVREQUzScPP5"),
    "BOME": ("book-of-meme", "ukHH6c7mMyiWCf1b9pnWe25TSpkDDt3H5pQZgZ74J82"),
    "WEN": ("wen", "WENWENvqqNya429ubCdR81ZmD69brwQaaBYY6p3LCpk"),
    "TRUMP": ("official-trump", "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"),
    "FARTCOIN": ("fartcoin", "9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYCDQbgpUMP"),
}

_ADDRESS_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
_CASHTAG_RE = re.compile(r"\$([A-Za-z]{2,12})\b")


def is_address(text: str) -> bool:
    return bool(_ADDRESS_RE.fullmatch(text.strip()))


def extract_mentions(text: str) -> list[str]:
    """Pull candidate token mentions out of a free-form query, in order."""
    mentions: list[str] = []

    addr = _ADDRESS_RE.search(text)
    if addr:
        mentions.append(addr.group(0))

    for m in _CASHTAG_RE.finditer(text):
        mentions.append(m.group(1).upper())

    upper_words = re.findall(r"\b[A-Z][A-Z0-9]{1,11}\b", text)
    for w in upper_words:
        if w in KNOWN and w not in mentions:
            mentions.append(w)

    if not mentions:  # lowercase bare words, e.g. "price of bonk"
        for w in re.findall(r"[A-Za-z]{2,12}", text):
            if w.upper() in KNOWN:
                mentions.append(w.upper())
                break
    return mentions


class Resolved:
    def __init__(self, symbol: str, coin_id: Optional[str], address: Optional[str],
                 name: Optional[str] = None):
        self.symbol = symbol
        self.coin_id = coin_id
        self.address = address
        self.name = name or symbol

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"Resolved({self.symbol}, id={self.coin_id}, addr={self.address})"


def resolve(mention: str, cg: CoinGeckoClient) -> Optional[Resolved]:
    """Resolve one mention to a coin id / mint address, or None."""
    if is_address(mention):
        return Resolved(symbol="?", coin_id=None, address=mention, name="onchain token")

    sym = mention.upper().lstrip("$")
    if sym in KNOWN:
        cid, addr = KNOWN[sym]
        return Resolved(symbol=sym, coin_id=cid, address=addr, name=sym)

    # Fall back to CoinGecko search; prefer Solana-platform coins, then rank.
    try:
        results = cg.search(sym).get("coins", [])
    except Exception:
        return None
    if not results:
        return None
    best = None
    for coin in results:
        if coin.get("symbol", "").upper() == sym:
            best = coin
            break
    best = best or results[0]
    return Resolved(
        symbol=best.get("symbol", sym).upper(),
        coin_id=best.get("id"),
        address=None,  # filled lazily from /coins/{id} platforms when needed
        name=best.get("name"),
    )
