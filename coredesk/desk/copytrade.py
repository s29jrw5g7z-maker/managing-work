"""Copy-mirror: buy right after a followed wallet buys (user, 2026-12-09:
"alles wat die wallets ook doen", chose "Direct na, kleine inzet").

A mirror buy skips the agents' vote, the $60k liquidity floor and the age
window. It keeps the basic check, and every step fails closed:
  - the wallet's buy is fresh (at most COPY_MIRROR_MAX_AGE_S old),
  - the coin has real volume and liquidity (`volume_check`, user 2026-12-09),
  - mint and freeze authority revoked, known token program (`guard.mint_check`),
  - a Jupiter buy and sell quote exist and the round trip loses at most
    COPY_MAX_ROUND_TRIP_PCT,
  - a current price exists, so the stop has an entry to measure from,
  - the kill switches (open positions, buys per hour, daily and total loss).
The stake is fixed (COPY_MIRROR_SOL, 0.05). Exits are the desk's own: the
stop, half at +30%, the trail, and "same exit" when that wallet sells."""
from __future__ import annotations

import logging
import time

from . import db, executor, guard, risk
from .candidate import Candidate
from .config import CONFIG
from .sources import dexscreener

logger = logging.getLogger("desk.copytrade")

LAMPORTS = 1_000_000_000


def size_lamports() -> int:
    """Fixed copy stake, never above the desk's own position size."""
    return min(int(CONFIG.copy_mirror_sol * LAMPORTS), guard.position_size_lamports())


async def volume_check(mint: str) -> str | None:
    """Only coins with real volume (user, 2026-12-09: "Moet altijd gewoon veel volume hebben en
    anders er niet in"): the busiest pair needs COPY_MIN_VOLUME_H1_USD in the last hour,
    COPY_MIN_VOLUME_M5_USD in the last 5 minutes and COPY_MIN_LIQUIDITY_USD. A missing number is
    a no. Returns the reason to skip, or None."""
    pair = dexscreener.best_pair_for_mint(await dexscreener.get_pairs_for_mints([mint]), mint)
    if not pair:
        return "geen markt gevonden"
    vol = pair.get("volume") or {}
    h1, m5 = vol.get("h1"), vol.get("m5")
    liq = (pair.get("liquidity") or {}).get("usd")
    if h1 is None or m5 is None or liq is None:
        return "volume onbekend"
    if float(h1) < CONFIG.copy_min_volume_h1_usd:
        return f"te weinig volume: ${float(h1):,.0f} in 1 uur (min ${CONFIG.copy_min_volume_h1_usd:,.0f})"
    if float(m5) < CONFIG.copy_min_volume_m5_usd:
        return f"te weinig volume: ${float(m5):,.0f} in 5 min (min ${CONFIG.copy_min_volume_m5_usd:,.0f})"
    if float(liq) < CONFIG.copy_min_liquidity_usd:
        return f"te weinig liquiditeit: ${float(liq):,.0f} (min ${CONFIG.copy_min_liquidity_usd:,.0f})"
    return None


async def mirror(address: str, buy: dict, who: str, symbol: str | None, now: float | None = None) -> dict:
    """One followed wallet's buy -> maybe our own buy. Returns {'outcome', 'why'}."""
    from .loop import _buy_lock, kill_switch, recently_exited  # lazy: loop imports copywatch

    now = time.time() if now is None else now
    mint = buy["mint"]
    sym = symbol or mint[:6]

    def done(outcome: str, why: str = "") -> dict:
        db.log_decision(mint, "copy", outcome, reason=why, detail={"wallet": address, "sol": buy.get("sol")})
        if outcome != "bought":
            db.log_event("copy", f"Kopie ${sym} van {who} niet gekocht: {why}", mint, symbol, {"wallet": address})
        return {"outcome": outcome, "why": why}

    if CONFIG.copy_mirror_sol <= 0:
        return {"outcome": "off", "why": "COPY_MIRROR_SOL is 0"}
    if now - buy["ts"] > CONFIG.copy_mirror_max_age_s:
        return done("skip", f"te laat ({now - buy['ts']:.0f} s na hun koop)")
    if db.has_open_position(mint):
        return done("skip", "al open")
    if recently_exited(mint):
        return done("skip", "net verkocht")
    try:
        why = await volume_check(mint)
    except Exception as exc:  # noqa: BLE001  fail closed
        return done("error", f"volume onbekend: {type(exc).__name__}")
    if why:
        return done("reject", why)
    size = size_lamports()
    try:
        await guard.mint_check(mint)
        rt = await guard.round_trip_loss_pct(mint, size=size, cap_pct=CONFIG.copy_max_round_trip_pct)
    except guard.Reject as exc:
        return done("reject", f"{exc.rule}: {exc.detail}")
    except Exception as exc:  # noqa: BLE001  fail closed
        return done("error", f"{type(exc).__name__}")
    price = await risk.current_price(mint)
    if not price:
        return done("reject", "geen koers, stop kan niet meten")
    c = Candidate(mint=mint, symbol=sym, source="copy", discovered_ts=now, price_usd=price)
    async with _buy_lock:
        blocked = "al open" if db.has_open_position(mint) else kill_switch()
        if blocked:
            return done("blocked", blocked)
        try:
            res = await executor.buy(c, rt, agree=0, size_lamports=size)
        except Exception as exc:  # noqa: BLE001  fail closed
            return done("error", f"koop mislukt: {type(exc).__name__}: {exc}".splitlines()[0][:200])
    db.log_decision(mint, "copy", "bought", detail={"wallet": address, **res})
    live = res["status"] != "simulated"
    db.log_event("buy", f"Kopie gekocht ${sym}: {who} kocht {buy.get('sol', 0):.2f} SOL, wij "
                        f"{res['size_sol']:.2f} SOL{'' if live else ' (papier)'}", mint, symbol,
                 {"size_sol": res["size_sol"], "status": res["status"], "copy": address, "round_trip_pct": rt})
    logger.info("BUY %s %s size=%.4f SOL (%s) copy of %s", sym, mint, res["size_sol"], res["status"], who)
    return {"outcome": "bought", "why": ""}
