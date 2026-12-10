"""Executor: places the trade. Paper mode (default) records a fill at the last
price plus estimated costs; nothing is signed or sent. Live mode needs
LIVE_TRADING=true, SOLANA_PRIVATE_KEY and JUPITER_API_KEY; it swaps through
Jupiter and signs locally in wallet.py. No custodial bot or third-party
wallet ever holds the key."""
from __future__ import annotations

import asyncio

from . import costs, db, jupiter
from .candidate import Candidate
from .config import CONFIG
from .guard import LAMPORTS_PER_SOL, position_size_lamports


class ExecutionRejected(Exception):
    pass


TX_LOCK = asyncio.Lock()  # a live buy and the closing of empty token accounts never overlap


def compounder_size(free_lamports: int) -> int:
    """COMPOUNDER_PCT of the free SOL; 0 when that is under COMPOUNDER_MIN_SOL."""
    size = int(max(0, free_lamports) * CONFIG.compounder_pct / 100)
    return size if size >= int(CONFIG.compounder_min_sol * LAMPORTS_PER_SOL) else 0


def _paper_free_lamports() -> int:
    from .guard import effective_stack_sol
    used = sum(float(p["size_sol"] or 0) for p in db.open_positions())
    return int((effective_stack_sol() - used) * LAMPORTS_PER_SOL)


async def buy(c: Candidate, round_trip_loss_pct: float | None = None, agree: int | None = None,
              size_lamports: int | None = None) -> dict:
    fixed = size_lamports  # copies pass their own fixed stake; the desk passes none
    size_lamports = size_lamports or position_size_lamports()
    if CONFIG.compounder_pct > 0 and not CONFIG.live_trading:
        size_lamports = compounder_size(_paper_free_lamports())
        if not size_lamports:
            raise ExecutionRejected("compounder: te weinig vrije SOL")
    size_sol = size_lamports / LAMPORTS_PER_SOL

    if not CONFIG.live_trading:
        slip = costs.slippage_pct(round_trip_loss_pct)
        entry_costs = costs.buy_costs_sol(size_sol, slip)
        db.log_order(c.mint, "buy", "paper", size_sol, c.price_usd, CONFIG.slippage_bps, None, "simulated",
                     {"estimated_costs_sol": entry_costs, "slippage_pct_per_side": slip})
        db.open_position(c.mint, c.symbol, c.price_usd or 0.0, size_sol, entry_costs_sol=entry_costs,
                         mode="paper", slippage_pct=slip, agree=agree)
        return {"status": "simulated", "price_usd": c.price_usd, "size_sol": size_sol, "costs_sol": entry_costs}

    missing = CONFIG.require_live_prerequisites()
    if missing:
        db.log_order(c.mint, "buy", "live", size_sol, c.price_usd, CONFIG.slippage_bps, None, "rejected",
                     {"missing": missing})
        raise ExecutionRejected(f"live prerequisites missing: {missing}")

    from . import rpc, wallet  # lazy: paper mode never touches the signing path

    taker = wallet.public_key()
    reserve = int(CONFIG.live_sol_reserve * LAMPORTS_PER_SOL)
    balance = await rpc.get_sol_balance(taker)
    if CONFIG.compounder_pct > 0:
        # 2026-12-10, user: "vanaf 0.01 sol ... al coins gekocht": a fixed stake (copy) shrinks to
        # the compounder size when the wallet is small, so every route can buy with little SOL.
        comp = compounder_size(balance - reserve)
        size_lamports = (min(fixed, comp) if fixed else comp) or size_lamports
        size_sol = size_lamports / LAMPORTS_PER_SOL
    if balance < size_lamports + reserve:
        db.log_order(c.mint, "buy", "live", size_sol, c.price_usd, CONFIG.slippage_bps, None, "rejected",
                     {"sol_balance": balance / LAMPORTS_PER_SOL, "reserve_sol": CONFIG.live_sol_reserve})
        raise ExecutionRejected(f"te weinig SOL: {balance / LAMPORTS_PER_SOL:.4f} in de wallet, nodig "
                                f"{size_sol:.4f} + {CONFIG.live_sol_reserve} reserve")
    async with TX_LOCK:
        return await _live_buy(c, size_lamports, size_sol, taker, agree)


async def _live_buy(c: Candidate, size_lamports: int, size_sol: float, taker: str, agree: int | None) -> dict:
    from . import wallet

    order = await jupiter.get_order(jupiter.SOL_MINT, c.mint, size_lamports, taker, CONFIG.slippage_bps)
    if not order.get("transaction"):
        msg = order.get("errorMessage") or order.get("error") or "geen transactie"
        db.log_order(c.mint, "buy", "live", size_sol, c.price_usd, CONFIG.slippage_bps, None, "rejected",
                     {"jupiter": msg})
        raise ExecutionRejected(f"Jupiter: {msg}")
    impact = abs(float(order.get("priceImpactPct") or 0)) * 100
    if impact > CONFIG.max_price_impact_pct:
        db.log_order(c.mint, "buy", "live", size_sol, c.price_usd, CONFIG.slippage_bps, None, "rejected",
                     {"price_impact_pct": impact})
        raise ExecutionRejected(f"price impact {impact:.2f}% above cap")
    signed = jupiter.encode_signed_tx(wallet.sign_versioned_tx(jupiter.decode_unsigned_tx(order)))
    result = await jupiter.execute_signed(signed, order["requestId"])
    status, sig = result.get("status", "unknown"), result.get("signature")
    db.log_order(c.mint, "buy", "live", size_sol, c.price_usd, CONFIG.slippage_bps, sig, status, result)
    if status in ("Success", "filled"):
        db.open_position(c.mint, c.symbol, c.price_usd or 0.0, size_sol, mode="live", agree=agree)
        return {"status": "filled", "price_usd": c.price_usd, "size_sol": size_sol, "tx_sig": sig}
    raise ExecutionRejected(f"live execute returned status={status}")


async def _sol_received(result: dict, taker: str) -> float | None:
    """SOL that really came back from a live sell. On 2026-12-09 DUGE was logged
    at +13.8% from DexScreener's price while the wallet got 0.0896 SOL for a
    0.1 SOL buy. Jupiter's outputAmountResult first, else the wallet's balance
    change in the transaction. Best effort: None when neither can be read."""
    from . import rpc

    try:
        out = int(result.get("outputAmountResult") or 0)
        if out > 0:
            return out / LAMPORTS_PER_SOL
        if result.get("signature"):
            change = await rpc.sol_change(result["signature"], taker)
            if change is not None and change > 0:
                return change / LAMPORTS_PER_SOL
    except Exception:  # noqa: BLE001
        pass
    return None


NO_BALANCE = "no_balance"      # the wallet holds none of the token any more
EXIT_RETRY_SLIPPAGE_BPS = 1500  # second try of an exit: up to 15% slippage


async def sell(mint: str, size_sol: float, price_usd: float | None, reason: str, fraction: float = 1.0) -> dict:
    """Sells the whole token balance, or `fraction` of it (take-profit)."""
    if not CONFIG.live_trading:
        db.log_order(mint, "sell", "paper", size_sol, price_usd, CONFIG.slippage_bps, None, "simulated",
                     {"reason": reason})
        return {"status": "simulated", "price_usd": price_usd}

    missing = CONFIG.require_live_prerequisites()
    if missing:
        db.log_order(mint, "sell", "live", size_sol, price_usd, CONFIG.slippage_bps, None, "rejected",
                     {"missing": missing, "reason": reason})
        return {"status": "rejected", "price_usd": price_usd}

    from . import rpc, wallet

    taker = wallet.public_key()
    amount = await rpc.get_token_balance_raw(taker, mint)
    if 0 < fraction < 1:
        amount = int(amount * fraction)
    if amount <= 0:
        db.log_order(mint, "sell", "live", size_sol, price_usd, CONFIG.slippage_bps, None, "rejected",
                     {"reason": reason, "error": "no token balance"})
        return {"status": NO_BALANCE, "price_usd": price_usd}
    # An exit must get out: when the first try fails (price moved past the
    # slippage), ask a fresh quote at once with room for a falling price instead
    # of waiting a whole risk cycle while it drops further.
    result: dict = {}
    for slippage in (CONFIG.slippage_bps, max(CONFIG.slippage_bps, EXIT_RETRY_SLIPPAGE_BPS)):
        order = await jupiter.get_order(mint, jupiter.SOL_MINT, amount, taker, slippage)
        if not order.get("transaction"):
            msg = order.get("errorMessage") or order.get("error") or "geen transactie"
            db.log_order(mint, "sell", "live", size_sol, price_usd, slippage, None, "rejected",
                         {"reason": reason, "jupiter": msg})
            result = {"status": f"Jupiter: {msg}"}
            continue
        signed = jupiter.encode_signed_tx(wallet.sign_versioned_tx(jupiter.decode_unsigned_tx(order)))
        result = await jupiter.execute_signed(signed, order["requestId"])
        db.log_order(mint, "sell", "live", size_sol, price_usd, slippage, result.get("signature"),
                     result.get("status", "unknown"), {**result, "reason": reason})
        if result.get("status") in ("Success", "filled"):
            return {"status": result["status"], "price_usd": price_usd, "tx_sig": result.get("signature"),
                    "sol_out": await _sol_received(result, taker)}
        amount = await rpc.get_token_balance_raw(taker, mint)  # a failed swap leaves the tokens; re-read anyway
        if amount <= 0:
            break
    return {"status": result.get("status", "unknown"), "price_usd": price_usd, "tx_sig": result.get("signature")}
