"""Gives back the rent of empty token accounts. Every coin the wallet ever
held leaves a token account behind after the sale, and each one locks about
0.002 SOL. On 2026-12-09 the burner had 14 of them (about 0.028 SOL). Live
mode only; it never touches an account that still holds tokens, the account
of an open position, or one of a coin bought in the last 10 minutes. The one
exception is BURN_MINTS: spam tokens the user named, which are burned first."""
from __future__ import annotations

import asyncio
import base64
import logging
import time

from . import db, rpc
from .config import CONFIG

logger = logging.getLogger("desk.reclaim")

RENT_SOL = 0.00204
BATCH = 8               # close at most this many accounts per transaction
EVERY_SECONDS = 1800
RECENT_BUY_SECONDS = 600
# Spam tokens without a market that the user asked to remove; their tokens are
# burned and the account closed. Only mints named here, never a rule, because
# a sniper position before migration also has no DEX market.
BURN_MINTS = {
    "D3CvgpJoLPahrvwJHPrvhRWvDC1jMhtyaFUa4bJMrVAW",  # 2026-12-09 "Verwijder en ga live"
}


def closable(accounts: list[dict], open_mints: set[str], recent_mints: set[str]) -> list[dict]:
    return [a for a in accounts
            if a["amount"] == 0 and a["mint"] not in open_mints and a["mint"] not in recent_mints]


def burnable(accounts: list[dict], open_mints: set[str]) -> list[dict]:
    return [a for a in accounts
            if a["amount"] > 0 and a["mint"] in BURN_MINTS and a["mint"] not in open_mints]


def _recent_buy_mints(now: float) -> set[str]:
    with db.connect() as conn:
        rows = conn.execute("SELECT DISTINCT mint FROM orders WHERE side='buy' AND ts >= ?",
                            (now - RECENT_BUY_SECONDS,)).fetchall()
    return {r[0] for r in rows}


async def reclaim_once(now: float | None = None) -> int:
    """Burns and closes the spam accounts of BURN_MINTS and closes empty token
    accounts; returns how many accounts were closed."""
    if not CONFIG.live_trading or CONFIG.require_live_prerequisites():
        return 0
    from . import executor, rpc, wallet

    now = time.time() if now is None else now
    owner = wallet.public_key()
    async with executor.TX_LOCK:  # no buy is in flight while accounts close
        accounts = await rpc.get_token_accounts(owner)
        open_mints = {p["mint"] for p in db.open_positions()}
        todo = closable(accounts, open_mints, _recent_buy_mints(now))
        sent = 0
        spam = burnable(accounts, open_mints)
        if spam:
            signed = wallet.sign_burn_and_close([(a["address"], a["mint"], a["program"], a["amount"]) for a in spam],
                                                await rpc.get_latest_blockhash())
            sig = await rpc.send_transaction(base64.b64encode(signed).decode())
            logger.info("reclaim: burned and closed %d spam token accounts (%s)", len(spam), sig)
            db.log_event("found", f"{len(spam)} spamtoken(s) zonder markt verbrand en account gesloten")
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            signed = wallet.sign_close_accounts([(a["address"], a["program"]) for a in batch],
                                                await rpc.get_latest_blockhash())
            sig = await rpc.send_transaction(base64.b64encode(signed).decode())
            sent += len(batch)
            logger.info("reclaim: closed %d empty token accounts (%s)", len(batch), sig)
    if sent:
        db.log_event("found", f"{sent} lege token-accounts gesloten, ~{sent * RENT_SOL:.3f} SOL huur terug")
    return sent + len(spam)


async def reclaim_loop() -> None:
    await asyncio.sleep(60)  # let the desk settle after a restart
    while True:
        try:
            await reclaim_once()
        except Exception as exc:  # noqa: BLE001  never let this stop the desk
            logger.warning("reclaim failed: %s", rpc.safe_reason(exc))
        await asyncio.sleep(EVERY_SECONDS)
