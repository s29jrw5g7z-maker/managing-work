"""RugCheck single-token report (keyless, free). Used as a cross-check on
top of RPC ground truth for mint/freeze authority, plus LP-lock and
"rugged"/insider-network flags that RPC alone can't give us."""
from __future__ import annotations

import asyncio

import httpx

from ..config import CONFIG

BASE = "https://api.rugcheck.xyz/v1"


async def get_report(mint: str) -> dict:
    """The full single-token report. The /report/summary endpoint has no
    `rugged`, `creator` or `markets` fields, so the kill rules need this one."""
    headers = {}
    if CONFIG.rugcheck_api_key:
        headers["Authorization"] = f"Bearer {CONFIG.rugcheck_api_key}"
    async with httpx.AsyncClient() as client:
        for wait in (0.5, 1.5, None):
            resp = await client.get(f"{BASE}/tokens/{mint}/report", headers=headers, timeout=20)
            if resp.status_code != 429 or wait is None:
                break
            await asyncio.sleep(wait)
        resp.raise_for_status()
        return resp.json()
