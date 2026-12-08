"""GeckoTerminal keyless API. Rate-limited client-side to ~1 request every
6.5s (under the documented 10/min floor) with backoff on 429, per the
brief's warning that this endpoint isn't meant for aggressive polling."""
from __future__ import annotations

import asyncio
import time

import httpx

from ..config import CONFIG

BASE = "https://api.geckoterminal.com/api/v2"

_last_call = 0.0
_lock = asyncio.Lock()


async def _get(path: str, params: dict | None = None) -> dict:
    global _last_call
    async with _lock:
        wait = CONFIG.geckoterminal_min_interval_seconds - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        async with httpx.AsyncClient() as client:
            for attempt in range(3):
                resp = await client.get(f"{BASE}{path}", params=params, timeout=15,
                                         headers={"Accept": "application/json"})
                _last_call = time.monotonic()
                if resp.status_code == 429:
                    await asyncio.sleep(2 ** attempt * 3)
                    continue
                resp.raise_for_status()
                return resp.json()
    raise RuntimeError(f"geckoterminal {path} rate-limited after retries")


async def new_pools() -> list[dict]:
    data = await _get("/networks/solana/new_pools")
    return data.get("data", [])


async def trending_pools(duration: str = "1h") -> list[dict]:
    data = await _get("/networks/solana/trending_pools", params={"duration": duration})
    return data.get("data", [])


async def ohlcv(pool_address: str, timeframe: str = "minute", aggregate: int = 5, limit: int = 60) -> dict:
    data = await _get(
        f"/networks/solana/pools/{pool_address}/ohlcv/{timeframe}",
        params={"aggregate": aggregate, "limit": limit},
    )
    return data.get("data", {})
