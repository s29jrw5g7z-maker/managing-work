"""Ties the agents together: Scout -> Filter -> Analyst -> Bear -> veto/pass
-> Executor (buy) -> Risk (manages every open position's exit every cycle).
Kill switches are checked before any new position is opened; Risk itself is
never gated by them, because exits must always be allowed to run."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from . import alerts, db
from .agents import analyst, bear, executor, filter as filter_agent, risk, scout
from .config import CONFIG

logger = logging.getLogger("grokbot.orchestrator")


def _daily_loss_limit_hit() -> bool:
    return db.realized_pnl_today_pct() <= -CONFIG.daily_loss_limit_pct


def _flatten_requested() -> bool:
    return Path(CONFIG.flatten_flag_path).exists()


async def _clear_flatten_flag() -> None:
    path = Path(CONFIG.flatten_flag_path)
    if path.exists():
        path.unlink()


def _skip_candidate(mint: str) -> bool:
    """Already held, or the filter looked at it within the cooldown window."""
    return db.has_open_position(mint) or db.recently_filtered(mint, CONFIG.reject_cooldown_seconds)


async def evaluate_candidate(candidate) -> None:
    if _skip_candidate(candidate.mint):
        return
    evidence = await filter_agent.run_safe(candidate)
    if evidence is None:
        return  # already logged by filter_agent

    analyst_result = await analyst.run(candidate, evidence)
    bear_result = await bear.run(candidate, analyst_result)

    score = analyst_result.get("score", 0.0)
    passes_score = score >= CONFIG.analyst_pass_score
    vetoed = bear_result["unrebutted_count"] > 0

    if vetoed:
        outcome = "veto"
    elif passes_score:
        outcome = "pass"
    else:
        outcome = "reject"

    db.log_debate(candidate.mint, score, analyst_result, bear_result,
                  bear_result["unrebutted_count"], outcome)

    if outcome != "pass":
        db.log_decision(candidate.mint, "bear", outcome,
                        reason=f"score={score:.2f} unrebutted={bear_result['unrebutted_count']}")
        return

    await maybe_buy(candidate, evidence.get("round_trip_loss_pct"))


async def maybe_buy(candidate, round_trip_loss_pct: float | None = None) -> None:
    if db.has_open_position(candidate.mint):
        db.log_decision(candidate.mint, "executor", "reject", reason="already_open")
        return
    open_count = len(db.open_positions())
    if open_count >= CONFIG.max_open_positions:
        db.log_decision(candidate.mint, "executor", "reject", reason="max_open_positions")
        return
    if db.trades_in_last_hour() >= CONFIG.max_trades_per_hour:
        db.log_decision(candidate.mint, "executor", "reject", reason="max_trades_per_hour")
        return
    if _daily_loss_limit_hit():
        db.log_decision(candidate.mint, "executor", "reject", reason="daily_loss_limit_hit")
        return

    try:
        result = await executor.buy(candidate, round_trip_loss_pct)
        db.log_decision(candidate.mint, "executor", "pass", detail=result)
        logger.info("BUY %s (%s) size=%.4f SOL status=%s", candidate.symbol, candidate.mint,
                    result.get("size_sol", 0.0), result.get("status"))
        await alerts.send(f"BUY {candidate.symbol} {candidate.mint} size={result.get('size_sol', 0.0):.4f} SOL "
                          f"price={result.get('price_usd')} status={result.get('status')}")
    except executor.ExecutionRejected as exc:
        db.log_decision(candidate.mint, "executor", "reject", reason=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("executor error on %s, treating as rejection (fail closed): %s", candidate.mint, exc)
        db.log_decision(candidate.mint, "executor", "error", reason=str(exc))


async def scout_loop(migration_queue: asyncio.Queue) -> None:
    while True:
        if _flatten_requested():
            await asyncio.sleep(CONFIG.scout_poll_seconds)
            continue
        try:
            candidates = await scout.poll_once()
            candidates += await scout.drain_migration_queue(migration_queue)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scout loop error this pass: %s", exc)
            candidates = []

        for candidate in candidates:
            try:
                await evaluate_candidate(candidate)
            except Exception as exc:  # noqa: BLE001
                logger.warning("evaluate_candidate error on %s: %s", candidate.mint, exc)
                db.log_decision(candidate.mint, "orchestrator", "error", reason=str(exc))

        await asyncio.sleep(CONFIG.scout_poll_seconds)


async def risk_loop() -> None:
    while True:
        if _flatten_requested():
            logger.warning("FLATTEN flag detected -- closing all open positions")
            closed = await risk.flatten_all()
            await _clear_flatten_flag()
            await alerts.send(f"FLATTEN: closed {len(closed)} position(s)")
        else:
            try:
                actions = await risk.check_all_positions()
                for action in actions:
                    logger.info("EXIT %s reason=%s pnl_pct=%.2f", action["mint"], action["reason"],
                                action["pnl_pct"])
                    await alerts.send(f"EXIT {action['mint']} reason={action['reason']} "
                                      f"pnl={action['pnl_pct']:.2f}%")
            except Exception as exc:  # noqa: BLE001
                logger.warning("risk loop error this pass: %s", exc)
        await asyncio.sleep(CONFIG.risk_poll_seconds)


async def migration_feed_loop(queue: asyncio.Queue) -> None:
    from .sources import pumpportal

    async for event in pumpportal.stream_migrations():
        await queue.put(event)


async def run_forever() -> None:
    db.init_db()
    logger.info("starting grokbot orchestrator -- live_trading=%s", CONFIG.live_trading)
    if CONFIG.live_trading:
        logger.warning("LIVE TRADING IS ENABLED. Real funds will be used.")
    await alerts.send("started")
    migration_queue: asyncio.Queue = asyncio.Queue()
    await asyncio.gather(
        scout_loop(migration_queue),
        risk_loop(),
        migration_feed_loop(migration_queue),
    )
