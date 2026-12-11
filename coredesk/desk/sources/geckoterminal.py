"""GeckoTerminal keyless API. Rate-limited client-side to ~1 request every
6.5s (under the documented 10/min floor), and paused after a 429, per the
brief's warning that this endpoint isn't meant for aggressive polling."""
from __future__ import annotations

import asyncio
import time

from ..config import CONFIG
from ..infra import http

BASE = "https://api.geckoterminal.com/api/v2"

_last_call = 0.0
_lock = asyncio.Lock()
_backoff = {"until": 0.0, "seconds": 0.0}
BACKOFF_MIN_SECONDS = 60.0
BACKOFF_MAX_SECONDS = 300.0


class Backoff(RuntimeError):
    """GeckoTerminal said 429 recently; calls are skipped until the pause ends."""


def paused() -> bool:
    """True while a 429 pause runs: callers skip the call (and the log line)."""
    return time.monotonic() < _backoff["until"]


async def _get(path: str, params: dict | None = None) -> dict:
    """One request, never a long wait: a 429 starts a pause (60s, doubling up to
    5 minutes) instead of retrying, so the scout loop is never held up. Railway's
    shared IP gets 429s from this keyless API; DexScreener and PumpPortal keep
    feeding the scout meanwhile."""
    global _last_call
    if time.monotonic() < _backoff["until"]:
        raise Backoff(f"geckoterminal paused {_backoff['until'] - time.monotonic():.0f}s after a 429")
    async with _lock:
        wait = CONFIG.geckoterminal_min_interval_seconds - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        async with http.session() as client:
            resp = await client.get(f"{BASE}{path}", params=params, timeout=15,
                                    headers={"Accept": "application/json"})
        _last_call = time.monotonic()
    if resp.status_code == 429:
        _backoff["seconds"] = min(BACKOFF_MAX_SECONDS, max(BACKOFF_MIN_SECONDS, _backoff["seconds"] * 2))
        _backoff["until"] = time.monotonic() + _backoff["seconds"]
        raise Backoff(f"geckoterminal {path} rate-limited, pausing {_backoff['seconds']:.0f}s")
    resp.raise_for_status()
    # Railway's shared IP is 429'd again soon after a pause: one success halves
    # the next pause instead of resetting it, so repeated 429s settle at a slow pace.
    _backoff["seconds"] = _backoff["seconds"] / 2 if _backoff["seconds"] >= 2 * BACKOFF_MIN_SECONDS else 0.0
    return resp.json()


LIST_TTL = 30.0   # the lists change slowly; scout and copy lookups share one answer


async def _list(path: str, params: dict | None = None) -> dict:
    key = "gecko:" + path + (str(sorted(params.items())) if params else "")
    return await http.cached(key, LIST_TTL, lambda: _get(path, params))


async def new_pools() -> list[dict]:
    data = await _list("/networks/solana/new_pools")
    return data.get("data", [])


async def trending_pools(duration: str = "1h") -> list[dict]:
    data = await _list("/networks/solana/trending_pools", params={"duration": duration})
    return data.get("data", [])


async def ohlcv(pool_address: str, timeframe: str = "minute", aggregate: int = 5, limit: int = 60,
                token: str | None = None) -> dict:
    """Candles [ts, open, high, low, close, volume]; `token` picks which side's price (a mint)."""
    params = {"aggregate": aggregate, "limit": limit}
    if token:
        params["token"] = token
    data = await _get(f"/networks/solana/pools/{pool_address}/ohlcv/{timeframe}", params=params)
    return data.get("data", {})


async def trades(pool_address: str) -> list[dict]:
    """The pool's latest trades (up to 300 in the last 24 h, newest first), each with
    kind buy/sell, the signer (tx_from_address) and both token amounts. Keyless and
    free: it replaces Helius Parsed Events for WHALE and ALPHA (2026-12-11)."""
    data = await _get(f"/networks/solana/pools/{pool_address}/trades")
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("geckoterminal trades: onverwacht antwoord")
    return rows
