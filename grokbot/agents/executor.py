"""Executor: sizes and places the trade. Paper mode (default) simulates a
fill at the current quote and logs it -- no signing, no network execute
call. Live mode requires LIVE_TRADING=true, a SOLANA_PRIVATE_KEY, and a
Jupiter API key; the key is loaded and used only inside wallet.py and never
touches a log line here."""
from __future__ import annotations

import logging

from .. import costs, db, jupiter
from ..candidate import Candidate
from ..config import CONFIG

logger = logging.getLogger("grokbot.executor")

LAMPORTS_PER_SOL = 1_000_000_000


class ExecutionRejected(Exception):
    pass


def position_size_lamports() -> int:
    size_sol = CONFIG.stack_size_sol * (CONFIG.position_size_pct / 100.0)
    return int(size_sol * LAMPORTS_PER_SOL)


async def buy(candidate: Candidate, round_trip_loss_pct: float | None = None) -> dict:
    """Returns {'status': 'simulated'|'filled'|'rejected', 'price_usd':..., 'size_sol':...}"""
    size_lamports = position_size_lamports()
    size_sol = size_lamports / LAMPORTS_PER_SOL

    if not CONFIG.live_trading:
        # Paper mode: log the intended order; "fill" at the last known price.
        price_usd = candidate.price_usd
        slip = costs.slippage_pct(round_trip_loss_pct)
        entry_costs = costs.buy_costs_sol(size_sol, slip)
        db.log_order(candidate.mint, "buy", "paper", size_sol, price_usd, CONFIG.slippage_bps,
                     tx_sig=None, status="simulated",
                     detail={"estimated_costs_sol": entry_costs, "slippage_pct_per_side": slip})
        db.open_position(candidate.mint, candidate.symbol, price_usd or 0.0, size_sol,
                         entry_costs_sol=entry_costs, mode="paper", slippage_pct=slip)
        return {"status": "simulated", "price_usd": price_usd, "size_sol": size_sol,
                "estimated_costs_sol": entry_costs}

    missing = CONFIG.require_live_prerequisites()
    if missing:
        db.log_order(candidate.mint, "buy", "live", size_sol, candidate.price_usd, CONFIG.slippage_bps,
                     tx_sig=None, status="rejected", detail={"missing": missing})
        raise ExecutionRejected(f"live trading prerequisites missing: {missing}")

    from .. import wallet  # imported lazily so paper mode never even imports solders signing path

    taker = wallet.public_key()
    order = await jupiter.get_order(
        input_mint=jupiter.SOL_MINT,
        output_mint=candidate.mint,
        amount_lamports=size_lamports,
        taker_pubkey=taker,
        slippage_bps=CONFIG.slippage_bps,
    )
    # Jupiter reports impact as a signed fraction (negative = worse price).
    price_impact_pct = abs(float(order.get("priceImpactPct") or 0)) * 100
    if price_impact_pct > CONFIG.max_price_impact_pct:
        db.log_order(candidate.mint, "buy", "live", size_sol, candidate.price_usd, CONFIG.slippage_bps,
                     tx_sig=None, status="rejected", detail={"price_impact_pct": price_impact_pct})
        raise ExecutionRejected(f"price impact {price_impact_pct:.2f}% exceeds cap")

    unsigned = jupiter.decode_unsigned_tx(order)
    signed_bytes = wallet.sign_versioned_tx(unsigned)
    signed_b64 = jupiter.encode_signed_tx(signed_bytes)
    result = await jupiter.execute_signed(signed_b64, order["requestId"])

    status = result.get("status", "unknown")
    tx_sig = result.get("signature")
    db.log_order(candidate.mint, "buy", "live", size_sol, candidate.price_usd, CONFIG.slippage_bps,
                 tx_sig=tx_sig, status=status, detail=result)
    if status == "Success" or status == "filled":
        db.open_position(candidate.mint, candidate.symbol, candidate.price_usd or 0.0, size_sol, mode="live")
        return {"status": "filled", "price_usd": candidate.price_usd, "size_sol": size_sol, "tx_sig": tx_sig}
    raise ExecutionRejected(f"live execute returned status={status}")


async def sell(mint: str, symbol: str, size_sol: float, current_price_usd: float | None, reason: str) -> dict:
    if not CONFIG.live_trading:
        db.log_order(mint, "sell", "paper", size_sol, current_price_usd, CONFIG.slippage_bps,
                     tx_sig=None, status="simulated", detail={"reason": reason})
        return {"status": "simulated", "price_usd": current_price_usd}

    missing = CONFIG.require_live_prerequisites()
    if missing:
        logger.error("cannot execute live sell for %s, prerequisites missing: %s", mint, missing)
        db.log_order(mint, "sell", "live", size_sol, current_price_usd, CONFIG.slippage_bps,
                      tx_sig=None, status="rejected", detail={"missing": missing, "reason": reason})
        return {"status": "rejected", "price_usd": current_price_usd}

    from .. import wallet

    from .. import rpc

    taker = wallet.public_key()
    token_amount = await rpc.get_token_balance_raw(taker, mint)
    if token_amount <= 0:
        db.log_order(mint, "sell", "live", size_sol, current_price_usd, CONFIG.slippage_bps,
                     tx_sig=None, status="rejected", detail={"reason": reason, "error": "no token balance"})
        return {"status": "rejected", "price_usd": current_price_usd}
    order = await jupiter.get_order(
        input_mint=mint,
        output_mint=jupiter.SOL_MINT,
        amount_lamports=token_amount,
        taker_pubkey=taker,
        slippage_bps=CONFIG.slippage_bps,
    )
    unsigned = jupiter.decode_unsigned_tx(order)
    signed_bytes = wallet.sign_versioned_tx(unsigned)
    signed_b64 = jupiter.encode_signed_tx(signed_bytes)
    result = await jupiter.execute_signed(signed_b64, order["requestId"])
    tx_sig = result.get("signature")
    db.log_order(mint, "sell", "live", size_sol, current_price_usd, CONFIG.slippage_bps,
                 tx_sig=tx_sig, status=result.get("status", "unknown"), detail={**result, "reason": reason})
    return {"status": result.get("status", "unknown"), "price_usd": current_price_usd, "tx_sig": tx_sig}
