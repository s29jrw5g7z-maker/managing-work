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

_state: dict = {"sol": None, "ts": None, "error": None, "address": None, "tokens_sol": None, "tokens_n": 0}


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
    try:
        _state["tokens_sol"], _state["tokens_n"] = await tokens_value_sol(address)
    except Exception as exc:  # noqa: BLE001  keep the last token value; the SOL balance is still right
        logger.info("token value failed: %s", type(exc).__name__)


async def tokens_value_sol(address: str) -> tuple[float, int]:
    """Every token the wallet holds, at its DexScreener price, in SOL: what Phantom adds to
    the SOL balance. A token without a market (a rugged leftover) counts as 0, as in Phantom."""
    from . import solprice
    from .sources import dexscreener
    held = [a for a in await rpc.get_token_accounts(address) if a.get("ui", 0) > 0]
    if not held:
        return 0.0, 0
    sol_usd = solprice.usd()
    if not sol_usd:  # right after a restart the price loop may not have run yet
        await solprice.refresh()
        sol_usd = solprice.usd()
    if not sol_usd:
        raise RuntimeError("no SOL price")
    pairs = await dexscreener.get_pairs_for_mints(sorted({a["mint"] for a in held}), max_age=30.0)
    value: dict[str, float] = {}
    for a in held:
        best = dexscreener.best_pair_for_mint(pairs, a["mint"])
        price = float(best["priceUsd"]) if best and best.get("priceUsd") else 0.0
        value[a["mint"]] = value.get(a["mint"], 0.0) + a["ui"] * price / sol_usd
    return sum(min(v, value_cap_sol(m)) for m, v in value.items()), len(held)


# 2026-12-11 00:22: DexScreener and the risk loop priced a fresh copy (TWO) at +902727%, the
# wallet "was worth" 522 SOL and the goal stop (0.22 SOL) sold everything and paused the bot.
# A token counts for at most MAX_VALUE_MULT (100x; user goal "first coin to go 20x") times the SOL paid for its open position, and a
# leftover without an open position for at most LEFTOVER_CAP_SOL. A real 20x is fully counted
# and a glitch (the one seen was 9000x) can no longer trip a goal.
MAX_VALUE_MULT = 100.0
LEFTOVER_CAP_SOL = 0.05


def value_cap_sol(mint: str) -> float:
    from . import db
    paid = sum(float(p["size_sol"] or 0) for p in db.open_positions() if p["mint"] == mint)
    return paid * MAX_VALUE_MULT if paid > 0 else LEFTOVER_CAP_SOL


def open_value_sol() -> float:
    """What the open positions would bring back, from the last price the risk loop saw."""
    from . import db
    total = 0.0
    for p in db.open_positions():
        entry, last = p["entry_price_usd"], p["last_price_usd"]
        if entry and last:
            total += float(p["size_sol"] or 0) * min(last / entry, MAX_VALUE_MULT)
    return total


def check_goal(now: float | None = None) -> bool:
    """Send the user one push message when the wallet first reaches WALLET_GOAL_USD.
    A flag file on the volume makes sure a restart does not send it again."""
    from . import alerts, db, solprice
    sol, usd = _state["sol"], solprice.usd(now)
    goal = CONFIG.wallet_goal_usd
    if sol is None or not usd or goal <= 0:
        return False
    tokens = _state["tokens_sol"] if _state["tokens_sol"] is not None else open_value_sol()
    worth = (sol + tokens) * usd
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


def check_goal_stop() -> bool:
    """GOAL_STOP_SOL reached (SOL plus open positions): pause the desk and sell
    everything, once per goal (user plan 2026-12-09: "First double my wallets size",
    then decide; the video's desk "stops itself" at its goal)."""
    from . import alerts, db
    goal, sol = CONFIG.goal_stop_sol, _state["sol"]
    if goal <= 0 or sol is None:
        return False
    tokens = _state["tokens_sol"] if _state["tokens_sol"] is not None else open_value_sol()
    worth = sol + tokens
    flag = Path(CONFIG.goal_stop_flag_path)
    if worth < goal or (flag.exists() and flag.read_text().strip() == f"{goal:.4f}"):
        return False
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(f"{goal:.4f}")
    Path(CONFIG.pause_flag_path).touch()
    Path(CONFIG.flatten_flag_path).touch()
    text = (f"DOEL: wallet {worth:.4f} SOL (doel {goal:.4f} SOL). De bot verkoopt alles en pauzeert. "
            f"Zet hem via Pauze weer aan als je verder wilt.")
    db.log_event("kill", text)
    alerts.notify(text)
    logger.info("goal stop: %.4f SOL >= %.4f", worth, goal)
    return True


def check_floor_stop() -> bool:
    """FLOOR_STOP_SOL reached from above (SOL plus open positions at or below it): pause the
    desk and the sniper and sell everything, once per floor (user 2026-12-10: "Helft van
    balans is gelijk stoppen"). Only on a fresh balance read; open positions count at the
    higher of the wallet's market value and the risk loop's last price, so a coin that
    DexScreener misses for a moment does not stop the bot by mistake."""
    from . import alerts, db
    floor, sol = CONFIG.floor_stop_sol, _state["sol"]
    if floor <= 0 or sol is None or _state["error"] is not None:
        return False
    worth = sol + max(_state["tokens_sol"] or 0.0, open_value_sol())
    flag = Path(CONFIG.floor_stop_flag_path)
    if worth > floor or (flag.exists() and flag.read_text().strip() == f"{floor:.4f}"):
        return False
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(f"{floor:.4f}")
    Path(CONFIG.pause_flag_path).touch()
    Path(CONFIG.flatten_flag_path).touch()
    text = (f"BODEM: wallet {worth:.4f} SOL (bodem {floor:.4f} SOL, de helft). De bot verkoopt alles "
            f"en pauzeert. Hij gaat pas weer aan als jij dat zegt.")
    db.log_event("kill", text)
    alerts.notify(text)
    logger.info("floor stop: %.4f SOL <= %.4f", worth, floor)
    return True


async def wallet_loop() -> None:
    if not enabled():
        return
    while True:
        await refresh()
        try:
            check_goal()
            check_goal_stop()
            check_floor_stop()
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
        # SOL plus every token in the wallet at market price: the number Phantom shows.
        "tokens_sol": _state["tokens_sol"], "tokens_n": _state["tokens_n"],
        "value_sol": None if sol is None else sol + (_state["tokens_sol"] or 0.0),
        "address": _state["address"],
        "age_s": age,
        "error": _state["error"],
        "drift_sol": None if sol is None else sol - desk_balance_sol,
        "reserve_sol": CONFIG.live_sol_reserve,
    }
