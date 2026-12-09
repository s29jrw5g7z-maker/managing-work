"""The real SOL balance of the burner wallet, for the dashboard.

The dashboard's main balance is the desk's own bookkeeping (start stack plus
net results). This module adds the on-chain number next to it, so the two can
be compared with what Phantom shows. Read-only: one `getBalance` call every
WALLET_POLL_SECONDS, only when live trading is on and a key is set. Only the
public address (shortened) and the balance go to the dashboard, never the key.
The numbers never go into push notifications."""
from __future__ import annotations

import asyncio
from pathlib import Path
import logging
import time

from . import rpc, wallet
from .config import CONFIG

logger = logging.getLogger("desk.walletbal")
LAMPORTS_PER_SOL = 1_000_000_000
POLL_SECONDS = 45
STALE_AFTER_SECONDS = 180

_state: dict = {"sol": None, "ts": None, "error": None, "address": None}


def _short(address: str) -> str:
    return f"{address[:4]}…{address[-4:]}"


def enabled() -> bool:
    return bool(CONFIG.live_trading and CONFIG.solana_private_key)


async def refresh() -> None:
    """One balance read. A failure keeps the last good number and records only
    the error type (RPC errors never carry the RPC URL)."""
    try:
        address = wallet.public_key()
        lamports = await rpc.get_sol_balance(address)
    except Exception as exc:  # noqa: BLE001
        _state["error"] = type(exc).__name__
        logger.info("wallet balance failed: %s", type(exc).__name__)
        return
    _state.update(sol=lamports / LAMPORTS_PER_SOL, ts=time.time(), error=None, address=_short(address))


def open_value_sol() -> float:
    """What the open positions would bring back, from the last price the risk loop saw."""
    from . import db
    total = 0.0
    for p in db.open_positions():
        entry, last = p["entry_price_usd"], p["last_price_usd"]
        if entry and last:
            total += float(p["size_sol"] or 0) * last / entry
    return total


def check_goal(now: float | None = None) -> bool:
    """Send the user one push message when the wallet first reaches WALLET_GOAL_USD.
    A flag file on the volume makes sure a restart does not send it again."""
    from . import alerts, db, solprice
    sol, usd = _state["sol"], solprice.usd(now)
    goal = CONFIG.wallet_goal_usd
    if sol is None or not usd or goal <= 0:
        return False
    worth = (sol + open_value_sol()) * usd
    flag = Path(CONFIG.wallet_goal_flag_path)
    if worth < goal or (flag.exists() and flag.read_text().strip() == f"{goal:.0f}"):
        return False
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(f"{goal:.0f}")
    text = f"Doel bereikt: je burner-wallet is ${worth:,.0f} waard (doel ${goal:,.0f}). De bot draait door."
    db.log_event("info", text)
    alerts.notify(text)
    logger.info("wallet goal reached: $%.0f >= $%.0f", worth, goal)
    return True


async def wallet_loop() -> None:
    if not enabled():
        return
    while True:
        await refresh()
        try:
            check_goal()
        except Exception as exc:  # noqa: BLE001  a goal message never stops the balance poll
            logger.warning("goal check failed: %s", type(exc).__name__)
        await asyncio.sleep(POLL_SECONDS)


def view(desk_balance_sol: float, now: float | None = None) -> dict:
    """What the dashboard shows. `drift_sol` is wallet minus the desk's own
    balance: fees, token-account rent and the reserve end up in it."""
    if not enabled():
        return {"enabled": False}
    now = now if now is not None else time.time()
    sol, ts = _state["sol"], _state["ts"]
    age = None if ts is None else now - ts
    fresh = sol is not None and age is not None and age <= STALE_AFTER_SECONDS
    return {
        "enabled": True,
        "ok": fresh and _state["error"] is None,
        "sol": sol,
        "address": _state["address"],
        "age_s": age,
        "error": _state["error"],
        "drift_sol": None if sol is None else sol - desk_balance_sol,
        "reserve_sol": CONFIG.live_sol_reserve,
    }
