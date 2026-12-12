"""The night loop: discovery -> guard -> 8 agents -> core -> executor, with
risk managing every open position on its own timer. Kill switches are
checked before every buy; exits are never blocked by them."""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from . import agents, alerts, claudereport, copywallets, copywatch, core, db, executor, guard, reclaim, risk, scout, shadow, solprice, wallethist, walletbal
from .candidate import Candidate
from .config import CONFIG

logger = logging.getLogger("desk.loop")

# Coins are checked in parallel, but the kill-switch check and the buy itself
# run one at a time, so parallel checks can never buy past max open positions
# or max buys per hour.
EVAL_CONCURRENCY = 4
_buy_lock = asyncio.Lock()


def flatten_requested() -> bool:
    return Path(CONFIG.flatten_flag_path).exists()


def clear_old_pause() -> bool:
    """Removes a pause flag set before CLEAR_PAUSE_BEFORE; a newer pause (pressed
    after that moment) stays. Returns True when a flag was removed."""
    flag = Path(CONFIG.pause_flag_path)
    if CONFIG.clear_pause_before <= 0 or not flag.exists():
        return False
    if flag.stat().st_mtime >= CONFIG.clear_pause_before:
        return False
    flag.unlink()
    db.log_event("info", "Oude pauze opgeheven bij de start (CLEAR_PAUSE_BEFORE): de bot handelt weer")
    return True


def reset_old_goal_flags() -> int:
    """Removes the goal-stop and wallet-goal flags written before RESET_GOAL_FLAGS_BEFORE, so a
    goal that tripped on a bad price is armed again. A newer flag (a real goal) stays."""
    if CONFIG.reset_goal_flags_before <= 0:
        return 0
    n = 0
    for path in (CONFIG.goal_stop_flag_path, CONFIG.wallet_goal_flag_path):
        flag = Path(path)
        if flag.exists() and flag.stat().st_mtime < CONFIG.reset_goal_flags_before:
            flag.unlink()
            n += 1
    if n:
        db.log_event("info", "Doel opnieuw actief: de vorige doelstop kwam door een foute prijs")
    return n


def paused() -> bool:
    return Path(CONFIG.pause_flag_path).exists()


def total_loss_hit() -> bool:
    """Half of the stack (TOTAL_LOSS_LIMIT_PCT) lost over all closed trades: the desk switches itself off."""
    limit = CONFIG.total_loss_limit_pct / 100 * CONFIG.stack_size_sol
    return limit > 0 and db.net_pnl_total_sol() <= -limit


def kill_switch() -> str | None:
    """Reason no new buy may happen right now, or None."""
    if total_loss_hit():
        return f"totaalverlies -{CONFIG.total_loss_limit_pct:.0f}% van de inzet geraakt, bot staat uit"
    if paused():
        return "gepauzeerd vanaf het dashboard"
    if len(db.open_positions()) >= CONFIG.max_open_positions:
        return f"max {CONFIG.max_open_positions} open posities"
    if db.buys_in_last_hour() >= CONFIG.max_trades_per_hour:
        return f"max {CONFIG.max_trades_per_hour} buys per uur"
    if db.net_pnl_today_sol() <= -CONFIG.daily_loss_limit_pct / 100 * CONFIG.stack_size_sol:
        return f"daglimiet -{CONFIG.daily_loss_limit_pct:.0f}% geraakt"
    return None


ERROR_RETRY_SECONDS = 30        # a check failed (429, timeout): that pass was a no, ask again soon
# Holder reads (getTokenLargestAccounts) that every RPC refused: free RPCs refuse them for
# Token-2022 coins (Pocket -32010, PublicNode needs a token, mainnet-beta 429s per method).
# Asking again every 30 s kept mainnet-beta's per-method limit tripped (2026-12-11), so wait longer.
HOLDER_READ_RETRY_SECONDS = 300
NO_BUY_RETRY_SECONDS = 90       # passed every safety check, agents said no: votes change fast
SOFT_RETRY_SECONDS = 300        # liquidity/volume/route just short: numbers can still grow
HARD_REJECT_SECONDS = 3600      # rarely changes; saves RPC credits for fresh coins
# Market numbers that can still grow, or lookups that can still appear.
SOFT_RULES = {"chasing_pump", "price_change_unknown", "min_liquidity", "min_volume_h24", "min_trades_h24", "price_unknown", "no_buy_route", "no_sell_route",
              "round_trip_loss", "late_entry", "late_entry_unknown", "rebuy_higher", "rugcheck_unavailable", "lp_lock_unknown", "holders_unknown", "bundles_unknown",
              "mcap_liquidity_ratio"}
HARD_RULES = {"mint_authority_live", "freeze_authority_live", "unknown_token_program", "token2022_extension",
              "rugged", "known_rug_deployer", "creator_split", "creator_unknown"}


# 2026-12-09: RUMORS and UEI were bought back 70-100 minutes after a win, 30-37% higher, and lost.
REENTRY_AFTER_LOSS_SECONDS = CONFIG.rebuy_wait_hours * 3600
REENTRY_AFTER_WIN_SECONDS = CONFIG.rebuy_wait_hours * 3600
REPEAT_LOSER_WINDOW_SECONDS = 24 * 3600


def recently_exited(mint: str, now: float | None = None) -> bool:
    """No rebuy right after an exit (on 2026-12-09 BITCAT was bought three times in
    20 minutes, once straight after a stop-loss)."""
    now = time.time() if now is None else now
    if db.losing_exits_since(mint, now - REPEAT_LOSER_WINDOW_SECONDS) >= 2:
        return True  # stopped out twice in a day (BITCAT, 2026-12-09): leave it for 24 hours
    last = db.last_exit(mint)
    if last is None:
        return False
    wait = REENTRY_AFTER_WIN_SECONDS if (last[1] or 0) > 0 else REENTRY_AFTER_LOSS_SECONDS
    return now - last[0] < wait


def cooldown_for(outcome: str, reason: str) -> float:
    """How long a coin is left alone after the guard decided on it."""
    if outcome == "error":
        return HOLDER_READ_RETRY_SECONDS if "getTokenLargestAccounts" in (reason or "") else ERROR_RETRY_SECONDS
    if outcome == "pass":
        return NO_BUY_RETRY_SECONDS
    if reason in HARD_RULES:
        return HARD_REJECT_SECONDS
    if reason in SOFT_RULES:
        return SOFT_RETRY_SECONDS
    return CONFIG.reject_cooldown_seconds


def skip(mint: str) -> bool:
    if db.has_open_position(mint) or recently_exited(mint):
        return True
    last = db.last_guard_decision(mint)
    return last is not None and time.time() - last[0] < cooldown_for(last[1], last[2])


def _retry_later(c: Candidate) -> None:
    """Soft rejects, errors and no-buys come back once their cooldown is over."""
    last = db.last_guard_decision(c.mint)
    if last and (last[1] in ("error", "pass") or last[2] in SOFT_RULES):
        scout.requeue(c.mint, cooldown_for(last[1], last[2]) + 5)


def _card(c: Candidate, steps: list[str], result: str, votes: list[dict] | None = None, **extra) -> None:
    db.log_event("card", result, c.mint, c.symbol,
                 {"steps": steps, "votes": votes or [], "mcap": c.market_cap_usd, "age_s": c.age_seconds, **extra})


async def evaluate(c: Candidate, dry_run: bool = False) -> dict:
    """One coin through the whole desk. With dry_run nothing is bought."""
    db.log_event("checking", f"Bezig met ${c.symbol}", c.mint, c.symbol, {"mcap": c.market_cap_usd})
    ev, steps, why = await guard.run(c)
    if ev is None:
        steps.append(f"Afgewezen: {why}")
        _card(c, steps, "reject")
        shadow.record(c, why)
        if not dry_run:
            _retry_later(c)
        return {"mint": c.mint, "symbol": c.symbol, "outcome": "reject", "why": why}

    votes = await agents.run_all(c, ev)
    db.log_votes(c.mint, c.symbol, votes)
    decision = await core.decide(c, ev, votes)
    steps.append(f"Agents: {decision['agree']}/{decision['of']} ja" + (f", nee: {', '.join(decision['no'])}"
                                                                        if decision["no"] else ""))
    if decision.get("claude"):
        steps.append(decision["claude"])
    if not decision["buy"]:
        db.log_decision(c.mint, "core", "reject", reason=decision["why"], detail=decision)
        steps.append(f"Geen koop: {decision['why']}")
        _card(c, steps, "pass_no_buy", votes)
        shadow.record(c, decision["why"])
        if not dry_run:
            _retry_later(c)
        return {"mint": c.mint, "symbol": c.symbol, "outcome": "no_buy", "why": decision["why"], "votes": votes}

    if dry_run:
        steps.append("Zou kopen (scan-once koopt niet)")
        _card(c, steps, "would_buy", votes)
        return {"mint": c.mint, "symbol": c.symbol, "outcome": "would_buy", "votes": votes}

    async with _buy_lock:
        blocked = "al open" if db.has_open_position(c.mint) else (
            "net verkocht" if recently_exited(c.mint) else kill_switch())
        if blocked:
            db.log_decision(c.mint, "executor", "reject", reason=blocked)
            steps.append(f"Kill switch: {blocked}")
            _card(c, steps, "blocked", votes)
            db.log_event("kill", f"Koop ${c.symbol} geblokkeerd: {blocked}", c.mint, c.symbol)
            if blocked not in ("al open", "net verkocht"):
                alerts.notify(f"Kill switch: {blocked}. Geen nieuwe buys, exits lopen door.", key=f"kill:{blocked}",
                              every_seconds=3600)
            return {"mint": c.mint, "symbol": c.symbol, "outcome": "blocked", "why": blocked}
        if CONFIG.live_trading:
            fresh = await risk.current_price(c.mint)
            if fresh:
                c.price_usd = fresh  # the entry the stop measures from: same source as the risk loop
        try:
            res = await executor.buy(c, ev.get("round_trip_loss_pct"), agree=decision["agree"])
        except Exception as exc:  # noqa: BLE001  fail closed
            reason = f"{type(exc).__name__}: {exc}"
            db.log_decision(c.mint, "executor", "error", reason=reason)
            steps.append(f"Koop mislukt: {reason}")
            _card(c, steps, "error", votes)
            return {"mint": c.mint, "symbol": c.symbol, "outcome": "error", "why": reason}
    db.log_decision(c.mint, "executor", "pass", detail=res)
    steps.append(f"Gekocht {res['size_sol']:.4f} SOL ({'papier' if res['status'] == 'simulated' else 'live'})")
    _card(c, steps, "bought", votes)
    db.log_event("buy", f"Gekocht ${c.symbol}: {decision['agree']}/{decision['of']} agents eens", c.mint, c.symbol,
                 {"size_sol": res["size_sol"], "mcap": c.market_cap_usd, "status": res["status"]})
    alerts.notify(f"Gekocht ${c.symbol} ({decision['agree']}/{decision['of']} agents eens), "
                  f"{res['size_sol']:.4f} SOL{' op papier' if res['status'] == 'simulated' else ''}")
    logger.info("BUY %s %s size=%.4f SOL (%s)", c.symbol, c.mint, res["size_sol"], res["status"])
    return {"mint": c.mint, "symbol": c.symbol, "outcome": "bought", "votes": votes}


async def evaluate_many(coins: list[Candidate]) -> None:
    """Check up to EVAL_CONCURRENCY coins at once; one failure never stops the rest."""
    sem = asyncio.Semaphore(EVAL_CONCURRENCY)

    async def one(c: Candidate) -> None:
        async with sem:
            try:
                await evaluate(c)
            except Exception as exc:  # noqa: BLE001
                logger.warning("evaluate failed on %s: %s", c.mint, exc)
                db.log_decision(c.mint, "loop", "error", reason=f"{type(exc).__name__}: {exc}".splitlines()[0][:200])

    await asyncio.gather(*(one(c) for c in coins))


async def scout_loop(queue: asyncio.Queue) -> None:
    last_prune = 0.0
    restored = scout.load_pending()
    if restored:
        logger.info("waiting list restored: %d coins", restored)
    while True:
        if not flatten_requested() and not paused():  # paused: no scanning, saves RPC credits
            try:
                await scout.poll_dexscreener()
                found = await scout.poll_once() + await scout.drain_migrations(queue)
            except Exception as exc:  # noqa: BLE001
                logger.warning("scout pass failed: %s", exc)
                found = []
            if time.time() - last_prune > 3600:
                db.prune()
                last_prune = time.time()
            fresh = list({c.mint: c for c in found if not skip(c.mint)}.values())
            if fresh:
                db.log_event("found", f"{len(fresh)} nieuwe coins in het venster", data={"n": len(fresh)})
            await evaluate_many(fresh)
        await asyncio.sleep(CONFIG.scout_poll_seconds)


_tripped: list[int] = []


async def risk_loop() -> None:
    while True:
        try:
            if total_loss_hit() and not (paused() and flatten_requested()) and not _tripped:
                _tripped.append(1)
                Path(CONFIG.pause_flag_path).touch()
                Path(CONFIG.flatten_flag_path).touch()
                db.log_event("kill", f"Totaalverlies -{CONFIG.total_loss_limit_pct:.0f}% geraakt: bot gepauzeerd, alles wordt verkocht")
                alerts.notify("STOP: de helft van de inzet is verloren. De bot staat uit en verkoopt alles.",
                              key="total-loss", every_seconds=3600)
            if flatten_requested():
                closed, left = await risk.flatten_all()
                if left == 0:  # keep the flag while anything is still open, so it retries
                    Path(CONFIG.flatten_flag_path).unlink(missing_ok=True)
                text = f"FLATTEN: {len(closed)} verkocht" + (f", {left} nog open" if left else "")
                db.log_event("kill", text)
                alerts.notify(text, key="flatten", every_seconds=300)
            else:
                for a in await risk.check_all():
                    logger.info("EXIT %s %s pnl=%.1f%%", a["symbol"], a["reason"], a["pnl_pct"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("risk pass failed: %s", exc)
        await asyncio.sleep(CONFIG.risk_poll_seconds)


HEARTBEAT_SECONDS = 3600


def heartbeat_text() -> str:
    """One line for the hourly "still alive" push. Counts only: notifications
    never carry wallet data or amounts."""
    mode = "LIVE" if CONFIG.live_trading else "papier"
    return (f"Grok Bot leeft nog ({mode}): {len(db.open_positions())} open, "
            f"{db.buys_in_last_hour()} buys laatste uur" + (", gepauzeerd" if paused() else ""))


async def heartbeat_loop() -> None:
    if not CONFIG.ntfy_topic:
        return
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        alerts.notify(heartbeat_text(), key="heartbeat", every_seconds=HEARTBEAT_SECONDS - 60)


async def migration_loop(queue: asyncio.Queue) -> None:
    from .sources import pumpportal

    async for event in pumpportal.stream_migrations():
        await queue.put(event)


async def run_forever() -> None:
    db.init_db()
    if copywallets.apply_swap():
        db.log_event("info", f"COPY: {len(copywallets.SWAP_OUT)} overspoelde wallets vervangen door "
                             f"{len(copywallets.SWAP_IN)} actieve")
    added = copywallets.apply_additions()
    if added:
        db.log_event("info", f"COPY: {added} Nansen-wallets toegevoegd")
    dropped = copywallets.apply_drops()
    if dropped:
        db.log_event("info", f"COPY: {dropped} wallet van de lijst gehaald (bot-achtige trader)")
    from urllib.parse import urlparse
    second = ", ".join(urlparse(u).hostname or "?" for u in CONFIG.solana_rpc_url_2.split(",") if u) or None
    logger.info("main RPC host: %s", urlparse(CONFIG.solana_rpc_url).hostname or "none")   # host only
    logger.info("reserve RPCs for reads: %s", second or "none")   # host only: a key lives in path or query
    have = set(copywallets.addresses())
    logger.info("COPY follows %d wallets (Nansen %d/%d in the list)", len(have),
                sum(a in have for a, _ in copywallets.ADD_IN), len(copywallets.ADD_IN))
    mode = "LIVE" if CONFIG.live_trading else "papier"
    db.log_event("info", f"Desk gestart ({mode}), 8 agents actief")
    if clear_old_pause():
        logger.info("old pause flag removed (CLEAR_PAUSE_BEFORE)")
    if reset_old_goal_flags():
        logger.info("old goal flags removed (RESET_GOAL_FLAGS_BEFORE)")
    logger.info("core desk started, live_trading=%s", CONFIG.live_trading)
    queue: asyncio.Queue = asyncio.Queue()
    from . import fastclimb
    await asyncio.gather(scout_loop(queue), risk_loop(), migration_loop(queue), walletbal.wallet_loop(), wallethist.hist_loop(),
                         reclaim.reclaim_loop(), copywatch.watch_loop(), solprice.price_loop(), heartbeat_loop(), shadow.shadow_loop(),
                         fastclimb.fastclimb_loop(kill_switch, _buy_lock), claudereport.remote_loop())
