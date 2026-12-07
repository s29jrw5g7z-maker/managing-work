"""DexScreener enrichment -- liquidity, volume, buys/sells, price change,
fdv/marketCap, pairCreatedAt. No "new pairs" endpoint exists here; this is
used only to enrich candidates discovered elsewhere, per the brief."""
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
