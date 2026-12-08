"""DexScreener: enrichment (liquidity, volume, buys/sells, price change,
fdv/marketCap, pairCreatedAt) plus discovery from the latest token profiles
and boosts. A profile or boost is paid promotion: it says a coin gets
attention, never that it is safe; every coin still goes through the guard."""
from __future__ import annotations

import httpx

BASE = "https://api.dexscreener.com"


async def get_pairs_for_mints(mints: list[str]) -> list[dict]:
    """Up to 30 comma-separated mint addresses per call."""
    if not mints:
        return []
    pairs_out: list[dict] = []
    async with httpx.AsyncClient() as client:
        for i in range(0, len(mints), 30):
            batch = mints[i : i + 30]
            resp = await client.get(f"{BASE}/latest/dex/tokens/{','.join(batch)}", timeout=15)
            resp.raise_for_status()
            data = resp.json()
            pairs_out.extend(data.get("pairs") or [])
    return pairs_out


def best_pair_for_mint(pairs: list[dict], mint: str) -> dict | None:
    """Picks the highest-liquidity pair for a given base token mint."""
    candidates = [p for p in pairs if p.get("baseToken", {}).get("address") == mint]
    if not candidates:
        return None
    return max(candidates, key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0))


DISCOVERY_PATHS = ("/token-profiles/latest/v1", "/token-boosts/latest/v1", "/token-boosts/top/v1")


async def discovered_mints(path: str) -> list[str]:
    """Solana mints from one DexScreener discovery list (60 requests/minute)."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{BASE}{path}", timeout=15)
        resp.raise_for_status()
        data = resp.json()
    rows = data if isinstance(data, list) else (data.get("data") or [])
    mints = [r.get("tokenAddress") for r in rows if isinstance(r, dict) and r.get("chainId") == "solana"]
    return list(dict.fromkeys(m for m in mints if m))
