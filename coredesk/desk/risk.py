"""Risk: every cycle, for every open position. Stop at -6% from entry; once a
position is +12%, a trailing stop 6% below the peak. A stop fills at
whatever price is left, so a crash can lose far more than 6%."""
from __future__ import annotations

import logging

from . import costs, db, executor
from .config import CONFIG
from .sources import dexscreener

logger = logging.getLogger("desk.risk")

REASON_NL = {"stop_loss": "stop -6%", "trailing_stop": "trailing stop", "manual_flatten": "alles verkocht"}


def record_exit(pos, reason: str, price: float | None, pnl_pct: float) -> dict:
    size = pos["size_sol"] or 0.0
    gross = size * pnl_pct / 100
    mode = pos["mode"] or "paper"
    if mode == "paper":
        trade_costs = (pos["entry_costs_sol"] or 0.0) + costs.sell_costs_sol(size + gross, pos["slippage_pct"])
        net = gross - trade_costs
    else:
        trade_costs = net = None
    db.log_exit(pos["mint"], pos["symbol"], reason, price or 0.0, pnl_pct, mode=mode, size_sol=size,
                gross_pnl_sol=gross, costs_sol=trade_costs, net_pnl_sol=net)
    shown = net if net is not None else gross
    db.log_event("sell", f"Verkocht ${pos['symbol']} {shown:+.4f} SOL ({REASON_NL.get(reason, reason)})",
                 pos["mint"], pos["symbol"], {"pnl_pct": pnl_pct, "net_sol": net, "gross_sol": gross})
    return {"mint": pos["mint"], "symbol": pos["symbol"], "reason": reason, "pnl_pct": pnl_pct, "net_sol": net}


def exit_reason(entry: float, peak: float, price: float, armed: bool) -> tuple[str | None, bool]:
    pnl = (price - entry) / entry * 100 if entry else 0.0
    if not armed and pnl >= CONFIG.trailing_trigger_pct:
        armed = True
    if pnl <= CONFIG.stop_loss_pct:
        return "stop_loss", armed
    if armed and peak and (price - peak) / peak * 100 <= -CONFIG.trailing_stop_pct:
        return "trailing_stop", armed
    return None, armed


async def check_all() -> list[dict]:
    positions = db.open_positions()
    if not positions:
        return []
    try:
        pairs = await dexscreener.get_pairs_for_mints([p["mint"] for p in positions])
    except Exception as exc:  # noqa: BLE001
        logger.warning("risk: price fetch failed, holding this cycle: %s", exc)
        return []
    actions = []
    for pos in positions:
        best = dexscreener.best_pair_for_mint(pairs, pos["mint"])
        if not best or not best.get("priceUsd"):
            logger.warning("risk: no price for %s this cycle", pos["mint"])
            continue
        price = float(best["priceUsd"])
        entry = pos["entry_price_usd"] or price
        peak = max(pos["peak_price_usd"] or entry, price)
        reason, armed = exit_reason(entry, peak, price, bool(pos["trailing_armed"]))
        if reason:
            await executor.sell(pos["mint"], pos["size_sol"], price, reason)
            actions.append(record_exit(pos, reason, price, (price - entry) / entry * 100 if entry else 0.0))
            db.close_position(pos["mint"])
        else:
            db.update_position(pos["mint"], peak, price, armed)
    return actions


async def flatten_all(reason: str = "manual_flatten") -> list[dict]:
    actions = []
    for pos in db.open_positions():
        try:
            best = dexscreener.best_pair_for_mint(await dexscreener.get_pairs_for_mints([pos["mint"]]), pos["mint"])
            price = float(best["priceUsd"]) if best and best.get("priceUsd") else None
        except Exception:  # noqa: BLE001
            price = None
        entry = pos["entry_price_usd"] or price or 0.0
        pnl = (price - entry) / entry * 100 if price and entry else 0.0
        await executor.sell(pos["mint"], pos["size_sol"], price, reason)
        actions.append(record_exit(pos, reason, price, pnl))
        db.close_position(pos["mint"])
    return actions
