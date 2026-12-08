"""SOL price in USD for the dashboard only (display, never used to trade).

One DexScreener lookup of wrapped SOL every POLL_SECONDS; the deepest
SOL/USDC or SOL/USDT pair gives the price. A failure keeps the last good
price; no price means the dashboard simply shows SOL."""
from __future__ import annotations

import asyncio
import logging
import time

from .sources import dexscreener

logger = logging.getLogger("desk.solprice")
WSOL = "So11111111111111111111111111111111111111112"
STABLES = {"USDC", "USDT"}
POLL_SECONDS = 60
STALE_AFTER_SECONDS = 600

_state: dict = {"usd": None, "ts": None}


def pick_price(pairs: list[dict]) -> float | None:
    best, best_liq = None, -1.0
    for p in pairs:
        if (p.get("baseToken") or {}).get("address") != WSOL:
            continue
        if ((p.get("quoteToken") or {}).get("symbol") or "").upper() not in STABLES:
            continue
        try:
            price = float(p.get("priceUsd"))
            liq = float((p.get("liquidity") or {}).get("usd") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0 and liq > best_liq:
            best, best_liq = price, liq
    return best


async def refresh() -> None:
    try:
        price = pick_price(await dexscreener.get_pairs_for_mints([WSOL]))
    except Exception as exc:  # noqa: BLE001
        logger.info("sol price failed: %s", type(exc).__name__)
        return
    if price:
        _state.update(usd=price, ts=time.time())


async def price_loop() -> None:
    while True:
        await refresh()
        await asyncio.sleep(POLL_SECONDS)


def usd(now: float | None = None) -> float | None:
    now = time.time() if now is None else now
    if _state["usd"] is None or _state["ts"] is None or now - _state["ts"] > STALE_AFTER_SECONDS:
        return None
    return _state["usd"]
