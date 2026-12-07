"""Risk: runs every poll cycle for every open position, before anything else
in the loop. Fixed -6% stop from entry; after +12% gain, arms a trailing
stop 6% below the peak. A stop only fills at whatever price is left when it
triggers -- this does not guarantee the configured loss is the worst case."""
from __future__ import annotations

import logging

from .. import db
from ..config import CONFIG
from ..sources import dexscreener
from . import executor

logger = logging.getLogger("grokbot.risk")


async def check_all_positions() -> list[dict]:
    positions = db.open_positions()
    if not positions:
        return []

    mints = [p["mint"] for p in positions]
    try:
        pairs = await dexscreener.get_pairs_for_mints(mints)
    except Exception as exc:  # noqa: BLE001
        logger.warning("risk: price fetch failed this cycle, holding (fail closed on exits too): %s", exc)
        return []

    actions = []
    for pos in positions:
        mint = pos["mint"]
        best = dexscreener.best_pair_for_mint(pairs, mint)
        if not best or not best.get("priceUsd"):
            logger.warning("risk: no price for open position %s this cycle", mint)
            continue
        price = float(best["priceUsd"])
        entry = pos["entry_price_usd"] or price
        peak = max(pos["peak_price_usd"] or entry, price)
        pnl_pct = ((price - entry) / entry) * 100 if entry else 0.0
        trailing_armed = bool(pos["trailing_armed"])

        if not trailing_armed and pnl_pct >= CONFIG.trailing_trigger_pct:
            trailing_armed = True

        exit_reason = None
        if pnl_pct <= CONFIG.stop_loss_pct:
            exit_reason = "stop_loss"
        elif trailing_armed:
            drawdown_from_peak_pct = ((price - peak) / peak) * 100 if peak else 0.0
            if drawdown_from_peak_pct <= -CONFIG.trailing_stop_pct:
                exit_reason = "trailing_stop"

        if exit_reason:
            result = await executor.sell(mint, pos["symbol"], pos["size_sol"], price, exit_reason)
            db.log_exit(mint, exit_reason, price, pnl_pct)
            db.close_position(mint)
            actions.append({"mint": mint, "reason": exit_reason, "pnl_pct": pnl_pct, "result": result})
        else:
            db.update_peak(mint, peak, trailing_armed)

    return actions


async def flatten_all(reason: str = "manual_flatten") -> list[dict]:
    """Market-sells every open position regardless of stop levels. The kill
    switch the brief calls for."""
    positions = db.open_positions()
    actions = []
    for pos in positions:
        mint = pos["mint"]
        try:
            pairs = await dexscreener.get_pairs_for_mints([mint])
            best = dexscreener.best_pair_for_mint(pairs, mint)
            price = float(best["priceUsd"]) if best and best.get("priceUsd") else None
        except Exception:  # noqa: BLE001
            price = None
        entry = pos["entry_price_usd"] or price or 0.0
        pnl_pct = ((price - entry) / entry) * 100 if price and entry else 0.0
        result = await executor.sell(mint, pos["symbol"], pos["size_sol"], price, reason)
        db.log_exit(mint, reason, price or 0.0, pnl_pct)
        db.close_position(mint)
        actions.append({"mint": mint, "reason": reason, "result": result})
    return actions
