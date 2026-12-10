"""What happened to the coins the desk rejected?

Every rejected coin's price is remembered; about two hours later it is read
again (one DexScreener call per 30 coins, no key). The dashboard then shows,
per rejection reason, how many went up a lot ("gemist") and how many fell
or vanished ("terecht"). This is information only: it never changes a
filter, a vote or a kill switch, and a failure here never touches trading.
Small samples say little; the dashboard shows the counts next to the shares."""
from __future__ import annotations

import asyncio
import logging
import time

from . import db
from .candidate import Candidate
from .sources import dexscreener

logger = logging.getLogger("desk.shadow")
HORIZON_SECONDS = 7200
GIVE_UP_SECONDS = 24 * 3600
POLL_SECONDS = 300
UP_PCT = 50.0
DOWN_PCT = -50.0


def reason_code(why: str) -> str:
    """Stable short code from a guard rule ("single_holder: largest 34%") or a
    core reason ("nee van WHALE, DEV", "2/8 eens, minimaal 4")."""
    why = (why or "").strip()
    if why.startswith("nee van "):
        return "nee van " + why[len("nee van "):].split(",")[0].strip()
    if "eens, minimaal" in why:
        return "te_weinig_agents"
    return (why.split(":", 1)[0].strip() or "onbekend")[:60]


def record(c: Candidate, why: str) -> None:
    try:
        db.log_shadow(c.mint, c.symbol, reason_code(why), c.price_usd, HORIZON_SECONDS)
    except Exception as exc:  # noqa: BLE001  never affects trading
        logger.info("shadow record failed: %s", type(exc).__name__)


async def resolve_once() -> int:
    rows = db.shadow_due(HORIZON_SECONDS)
    if not rows:
        return 0
    try:
        pairs = await dexscreener.get_pairs_for_mints([r["mint"] for r in rows])
    except Exception as exc:  # noqa: BLE001
        logger.info("shadow price fetch failed: %s", type(exc).__name__)
        return 0
    now = time.time()
    done = 0
    for r in rows:
        best = dexscreener.best_pair_for_mint(pairs, r["mint"])
        price = float(best["priceUsd"]) if best and best.get("priceUsd") else None
        if price and r["price_usd"]:
            db.shadow_resolve(r["id"], price, (price / r["price_usd"] - 1) * 100)
            done += 1
        elif now - r["ts"] > GIVE_UP_SECONDS:  # no price for a day: the coin is gone
            db.shadow_resolve(r["id"], None, None)
            done += 1
    return done


async def shadow_loop() -> None:
    passes = 0
    while True:
        try:
            await resolve_once()
        except Exception as exc:  # noqa: BLE001
            logger.info("shadow pass failed: %s", type(exc).__name__)
        if passes % 12 == 0:  # about once an hour: the vote-rule paper test in the log
            try:
                from . import votetest
                with db.connect() as conn:
                    logger.info(votetest.log_line(votetest.from_db(conn)))
            except Exception as exc:  # noqa: BLE001  information only
                logger.info("votetest failed: %s", type(exc).__name__)
        passes += 1
        await asyncio.sleep(POLL_SECONDS)


def summarize(rows: list[dict]) -> list[dict]:
    """Per reason: n resolved, share that rose >= UP_PCT, share that fell
    <= DOWN_PCT or vanished, median change. Only resolved rows count."""
    groups: dict[str, list] = {}
    for r in rows:
        if r.get("resolved_ts"):
            groups.setdefault(r["reason"], []).append(r["change_pct"])
    out = []
    for reason, changes in groups.items():
        n = len(changes)
        known = sorted(c for c in changes if c is not None)
        median = known[len(known) // 2] if known else None
        out.append({"reason": reason, "n": n,
                    "up_pct": round(100 * sum(1 for c in known if c >= UP_PCT) / n),
                    "down_pct": round(100 * (sum(1 for c in known if c <= DOWN_PCT) + changes.count(None)) / n),
                    "median": None if median is None else round(median, 1)})
    return sorted(out, key=lambda x: -x["n"])[:8]
