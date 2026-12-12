"""DexScreener: enrichment (liquidity, volume, buys/sells, price change,
fdv/marketCap, pairCreatedAt) plus discovery from the latest token profiles
and boosts. A profile or boost is paid promotion: it says a coin gets
attention, never that it is safe; every coin still goes through the guard."""
from __future__ import annotations

import time

from ..infra import http

BASE = "https://api.dexscreener.com"
PAIRS_TTL = 2.0          # seconds a mint's pairs are reused: the risk loop (every 3 s), scout,
                         # copywatch and shadow ask for the same coins; one request serves them all
_pairs: dict[str, tuple[float, list[dict]]] = {}


def _mine(pairs: list[dict], mint: str) -> list[dict]:
    return [p for p in pairs if mint in ((p.get("baseToken") or {}).get("address"),
                                         (p.get("quoteToken") or {}).get("address"))]


async def get_pairs_for_mints(mints: list[str], max_age: float = PAIRS_TTL) -> list[dict]:
    """Pairs of these mints, up to 30 per request; a mint fetched less than
    `max_age` seconds ago comes from memory. Raises on HTTP error."""
    if not mints:
        return []
    now = time.monotonic()
    want = list(dict.fromkeys(mints))
    stale = [m for m in want if not (m in _pairs and now - _pairs[m][0] < max_age)]
    for i in range(0, len(stale), 30):
        batch = stale[i : i + 30]

        async def fetch(batch=batch):
            async with http.limit("dexscreener", 0.25):
                async with http.session() as client:
                    resp = await client.get(f"{BASE}/latest/dex/tokens/{','.join(batch)}", timeout=15)
            resp.raise_for_status()
            return resp.json().get("pairs") or []
        got = await http.cached("dex:" + ",".join(batch), max_age, fetch)
        t = time.monotonic()
        for m in batch:
            _pairs[m] = (t, _mine(got, m))
    if len(_pairs) > 3000:
        for m in sorted(_pairs, key=lambda k: _pairs[k][0])[:1000]:
            _pairs.pop(m, None)
    out, seen = [], set()
    for m in want:
        for p in _pairs.get(m, (0, []))[1]:
            key = p.get("pairAddress") or id(p)
            if key not in seen:
                seen.add(key)
                out.append(p)
    return out


def reset() -> None:
    _pairs.clear()


def best_pair_for_mint(pairs: list[dict], mint: str) -> dict | None:
    """Picks the highest-liquidity pair for a given base token mint."""
    candidates = [p for p in pairs if p.get("baseToken", {}).get("address") == mint]
    if not candidates:
        return None
    return max(candidates, key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0))


DISCOVERY_PATHS = ("/token-profiles/latest/v1", "/token-boosts/latest/v1", "/token-boosts/top/v1")


async def discovered_mints(path: str) -> list[str]:
    """Solana mints from one DexScreener discovery list (60 requests/minute)."""
    async with http.limit("dexscreener", 0.25):
        async with http.session() as client:
            resp = await client.get(f"{BASE}{path}", timeout=15)
    resp.raise_for_status()
    data = resp.json()
    rows = data if isinstance(data, list) else (data.get("data") or [])
    mints = [r.get("tokenAddress") for r in rows if isinstance(r, dict) and r.get("chainId") == "solana"]
    return list(dict.fromkeys(m for m in mints if m))
