"""Risk: every cycle, for every open position. Stop at -6% from entry. At +30%
half is sold; the other half then has its stop at the entry price and runs:
the trail arms only from a +100% peak (25% below the peak, at least +50%
kept; from +150% 20%, at least +100%). A stop fills at whatever price is
left, so a crash can lose far more than 6%."""
from __future__ import annotations

import asyncio
import logging
import time

from . import alerts, copywatch, costs, db, executor, jupiter
from .config import CONFIG
from .sources import dexscreener

logger = logging.getLogger("desk.risk")

REASON_NL = {"stop_loss": "stop-loss", "break_even": "rest op instap verkocht", "trailing_stop": "trailing stop", "manual_flatten": "alles verkocht",
             "copy_exit": "gevolgde wallet verkocht",
             "take_profit": "winst gepakt, helft"}

# The sniper's +104% (2026-12-09, "I made it up") came from selling most of the
# coin at a big gain and letting the rest trail. The user: "Gebruik deze winst
# hoe je dat hebt gedaan". The desk does the same: at +30% half is sold at once,
# the other half keeps the normal trail (10% under the peak, never below +20%).
# 2026-12-09 08:55, user: "stap pas uit bij 150 procent winst ofzo ergens in die
# range niet met 2 euro winst". So no small-profit exits any more: half is sold
# at +150%, the trail only arms once a coin has doubled (+100% peak). Below that
# only the -6% stop sells.
# 2026-12-09 09:05, user: "Zorg voor meer groen minder rood". All 8 green bot
# trades since the evening before ended between +7% and +26%; none reached
# +100%, so the +150% rule turned them into stops. The user chose: half at +30%
# (green locked), the other half's stop moves to the entry price (it can no
# longer turn red) and it runs to the +100%/+150% trail.
TP1_PCT = 30.0
TP1_SELL_FRACTION = 0.5
ARM_PCT = 100.0
BREAK_EVEN_PCT = 0.0   # after the half at +30%: the rest is sold when it falls back to the entry


def record_exit(pos, reason: str, price: float | None, pnl_pct: float) -> dict:
    size = pos["size_sol"] or 0.0
    gross = size * pnl_pct / 100
    mode = pos["mode"] or "paper"
    if mode == "paper":
        trade_costs = (pos["entry_costs_sol"] or 0.0) + costs.sell_costs_sol(size + gross, pos["slippage_pct"])
        net = gross - trade_costs
    else:
        trade_costs = net = None
    try:
        agree = pos["agree"]
    except (KeyError, IndexError):
        agree = None
    db.log_exit(pos["mint"], pos["symbol"], reason, price or 0.0, pnl_pct, mode=mode, size_sol=size,
                gross_pnl_sol=gross, costs_sol=trade_costs, net_pnl_sol=net,
                source="kopie" if agree == 0 else "bot")  # copies are bought with agree=0
    shown = net if net is not None else gross
    alerts.notify(f"Verkocht ${pos['symbol']}: {shown:+.4f} SOL ({pnl_pct:+.1f}%, {REASON_NL.get(reason, reason)})")
    db.log_event("sell", f"Verkocht ${pos['symbol']} {shown:+.4f} SOL ({REASON_NL.get(reason, reason)})",
                 pos["mint"], pos["symbol"], {"pnl_pct": pnl_pct, "net_sol": net, "gross_sol": gross})
    return {"mint": pos["mint"], "symbol": pos["symbol"], "reason": reason, "pnl_pct": pnl_pct, "net_sol": net}


def video_profile() -> bool:
    """2026-12-09 23:35, user chose "Precies als de video" (Chief of Staff /
    Grok Bot: trail 12%, stop -18%, max 2 open): no half-sale, no break-even,
    the trail arms at TRAILING_TRIGGER_PCT and sells TRAILING_STOP_PCT under the peak."""
    return CONFIG.risk_profile == "video"


def exit_reason(entry: float, peak: float, price: float, armed: bool) -> tuple[str | None, bool]:
    pnl = (price - entry) / entry * 100 if entry else 0.0
    peak_pnl = (peak - entry) / entry * 100 if entry and peak else 0.0
    if video_profile():
        if not armed and max(pnl, peak_pnl) >= CONFIG.trailing_trigger_pct:
            armed = True
    elif not armed and pnl >= ARM_PCT:
        armed = True
    if pnl <= CONFIG.stop_loss_pct:
        return "stop_loss", armed
    if armed and peak and price <= trailing_stop_price(entry, peak):
        return "trailing_stop", armed
    return None, armed


# Let winners run (user, 2026-12-09: "sommige trades laten doorlopen voor meer
# winst"). The trail widens as the peak rises, so a strong runner is not sold
# on the first 6% dip, and a floor locks in part of the gain at each step.
# (peak gain %, trail % below the peak, minimum locked gain %)
# 2026-12-09 morning, user: "Veel dikke winsten niet zo snel eruit": winners
# left at +7% to +14% because a 6% trail sold on the first normal dip. From a
# +12% peak the trail is now 10% (never below +4%, so a winner stays a winner).
# From 08:55 on 2026-12-09 (see TP1_PCT): a +100% peak trails 25% (never below +50%),
# a +150% peak 20% (never below +100%).
TRAIL_TIERS = ((150.0, 20.0, 100.0), (100.0, 25.0, 50.0))


def trailing_stop_price(entry: float, peak: float) -> float:
    if video_profile():
        return peak * (1 - CONFIG.trailing_stop_pct / 100)
    gain = (peak - entry) / entry * 100 if entry else 0.0
    for min_gain, trail, floor in TRAIL_TIERS:
        if gain >= min_gain:
            return max(peak * (1 - trail / 100), entry * (1 + floor / 100))
    return peak * (1 - CONFIG.trailing_stop_pct / 100)


SOLD = {"simulated", "Success", "filled"}
# A live position whose tokens are no longer in the wallet (sold by a sell
# the bot counted as failed, or gone otherwise) can never be sold again. After
# this many empty reads in a row, and only for a position older than
# EMPTY_MIN_AGE_SECONDS (a fresh buy can read as 0 while the RPC lags), it is
# closed without an exit row, because its real result is unknown.
EMPTY_READS_TO_CLOSE = 3
EMPTY_MIN_AGE_SECONDS = 600
_empty_reads: dict[str, int] = {}


async def _take_profit(pos, price: float, pnl_pct: float) -> dict | None:
    """Sells TP1_SELL_FRACTION of the position and keeps the rest open."""
    try:
        res = await executor.sell(pos["mint"], pos["size_sol"], price, "take_profit", fraction=TP1_SELL_FRACTION)
    except Exception as exc:  # noqa: BLE001
        res = {"status": f"error {type(exc).__name__}"}
    if res.get("status") not in SOLD:
        logger.warning("take-profit of %s failed (%s), next cycle tries again", pos["mint"], res.get("status"))
        return None
    size = pos["size_sol"] or 0.0
    part = size * TP1_SELL_FRACTION
    if res.get("sol_out") and part > 0:
        pnl_pct = (res["sol_out"] / part - 1) * 100
    costs = pos["entry_costs_sol"]
    sold = {**dict(pos), "size_sol": part, "entry_costs_sol": costs * TP1_SELL_FRACTION if costs else costs}
    action = record_exit(sold, "take_profit", price, pnl_pct)
    db.take_partial(pos["mint"], size - part, costs * (1 - TP1_SELL_FRACTION) if costs else costs)
    _amounts.pop(pos["mint"], None)  # fewer tokens now: read the balance again
    return action


def _written_off(pos) -> bool:
    """Counts an empty-wallet sell; closes the position once it is clearly gone."""
    n = _empty_reads.get(pos["mint"], 0) + 1
    _empty_reads[pos["mint"]] = n
    age = time.time() - (pos["entry_ts"] or 0)
    if n < EMPTY_READS_TO_CLOSE or age < EMPTY_MIN_AGE_SECONDS:
        return False
    logger.warning("position %s has no tokens in the wallet after %d tries: closed without an exit", pos["mint"], n)
    db.close_position(pos["mint"])
    db.log_event("kill", f"${pos['symbol']} gesloten: geen tokens meer in de wallet (al verkocht of weg); "
                         f"resultaat staat niet in de telling", pos["mint"], pos["symbol"])
    _empty_reads.pop(pos["mint"], None)
    _amounts.pop(pos["mint"], None)
    return True


async def _sell_and_close(pos, reason: str, price: float | None, pnl_pct: float) -> dict | None:
    """Sells, and only records the exit and closes the position when the sell
    went through. A failed live sell keeps the position open, so the next
    cycle tries again instead of forgetting tokens still in the wallet."""
    try:
        res = await executor.sell(pos["mint"], pos["size_sol"], price, reason)
    except Exception as exc:  # noqa: BLE001
        res = {"status": f"error {type(exc).__name__}"}
    if res.get("status") == executor.NO_BALANCE and _written_off(pos):
        return None
    if res.get("status") != executor.NO_BALANCE:
        _empty_reads.pop(pos["mint"], None)
    if res.get("status") not in SOLD:
        logger.warning("sell of %s failed (%s), position stays open", pos["mint"], res.get("status"))
        db.log_event("kill", f"Verkoop ${pos['symbol']} mislukt ({res.get('status')}), opnieuw volgende ronde",
                     pos["mint"], pos["symbol"])
        alerts.notify(f"LET OP: verkoop ${pos['symbol']} mislukt ({res.get('status')}). De bot probeert het opnieuw.",
                      key=f"sellfail:{pos['mint']}", every_seconds=1800)
        return None
    size = pos["size_sol"] or 0.0
    if res.get("sol_out") and size > 0:  # a live sell: the wallet's real result beats the screen price
        price_pnl, pnl_pct = pnl_pct, (res["sol_out"] / size - 1) * 100
        if abs(pnl_pct - price_pnl) >= 3:
            logger.info("exit %s: price said %+.1f%%, wallet got %+.1f%%", pos["symbol"], price_pnl, pnl_pct)
    action = record_exit(pos, reason, price, pnl_pct)
    db.close_position(pos["mint"])
    _amounts.pop(pos["mint"], None)
    return action


def exit_price(best_pair: dict | None, jup_price: float | None) -> float | None:
    """The lower of DexScreener and Jupiter. DexScreener lags a falling coin
    (on 2026-12-09 the -6% stop realised -9.3% and -19.2%); taking the lower
    price lets the stop and the trail fire on the first source that sees the
    drop. Either source alone is used when the other has nothing."""
    prices = []
    if best_pair and best_pair.get("priceUsd"):
        try:
            prices.append(float(best_pair["priceUsd"]))
        except (TypeError, ValueError):
            pass
    if jup_price and jup_price > 0:
        prices.append(jup_price)
    return min(prices) if prices else None


async def _fetch_prices(mints: list[str]) -> tuple[list | None, dict | None]:
    async def dex():
        try:
            return await dexscreener.get_pairs_for_mints(mints)
        except Exception as exc:  # noqa: BLE001
            logger.warning("risk: DexScreener prices failed: %s", type(exc).__name__)
            return None

    async def jupiter_prices():
        try:
            return await jupiter.get_prices(mints)
        except jupiter.PricePaused as exc:
            if not str(exc).startswith("resting"):   # one line per failure, not one per 3 s
                logger.info("risk: Jupiter prices failed: %s", exc)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.info("risk: Jupiter prices failed: %s", type(exc).__name__)
            return None

    return tuple(await asyncio.gather(dex(), jupiter_prices()))


async def current_price(mint: str) -> float | None:
    """The price the stop will be measured with (lower of DexScreener and
    Jupiter), right now. The buy records this as the entry, so the stop
    starts from the same yardstick instead of a discovery price seconds or
    minutes old (RUMORS 2026-12-09 was stopped 2 s after its buy at "-6.1%")."""
    pairs, jup = await _fetch_prices([mint])
    return exit_price(dexscreener.best_pair_for_mint(pairs or [], mint), (jup or {}).get(mint))


# When the risk loop last priced each open position (the dashboard shows the age).
PRICE_TS: dict[str, float] = {}
LAST_CHECK: dict = {"ts": None}

_amounts: dict[str, int] = {}   # mint -> token amount held (fixed while the position is open)
MAX_PRICE_MULT = 100.0         # a price above 100x the entry is treated as a glitch (see check_all)
QUOTE_BELOW_PCT = 3.0           # quote positions the screen shows under +3%: a lagging feed hides a drop


async def _quote_pnl(pos) -> float | None:
    """The real result if we sold now: a Jupiter quote for the tokens we hold,
    against the SOL we paid. DexScreener and the price API lag a falling coin by
    seconds; the quote does not. None when anything fails (the screen price
    still applies, so a failure never blocks a stop)."""
    from . import rpc, wallet
    size = pos["size_sol"] or 0.0
    if size <= 0:
        return None
    try:
        amount = _amounts.get(pos["mint"])
        if not amount:
            amount = await rpc.get_token_balance_raw(wallet.public_key(), pos["mint"])
            if amount <= 0:
                return None
            _amounts[pos["mint"]] = amount
        out = int((await jupiter.get_quote(pos["mint"], jupiter.SOL_MINT, amount)).get("outAmount") or 0)
    except Exception as exc:  # noqa: BLE001
        logger.info("risk: sell quote for %s failed: %s", pos["mint"], type(exc).__name__)
        return None
    return (out / 1e9 / size - 1) * 100 if out else None


def _tp1_done(pos) -> bool:
    try:
        return bool(pos["tp1_done"])
    except (IndexError, KeyError):
        return False


async def check_all() -> list[dict]:
    positions = [p for p in db.open_positions() if p["mode"] != "pump"]  # sniper positions are managed by fastclimb
    if not positions:
        return []
    mints = [p["mint"] for p in positions]
    pairs, jup = await _fetch_prices(mints)
    if pairs is None and jup is None:
        logger.warning("risk: price fetch failed, holding this cycle")
        return []
    actions = []
    priced = []
    for pos in positions:
        price = exit_price(dexscreener.best_pair_for_mint(pairs or [], pos["mint"]), (jup or {}).get(pos["mint"]))
        if price is None:
            logger.warning("risk: no price for %s this cycle", pos["mint"])
            continue
        if pos["entry_price_usd"] and price > pos["entry_price_usd"] * MAX_PRICE_MULT:
            # 2026-12-11: a +902727% glitch would set an impossible peak, and the trail would
            # then sell on the next real price. Such a price is skipped, never acted on.
            logger.warning("risk: impossible price for %s (%+.0f%%), skipped this cycle", pos["mint"],
                           (price / pos["entry_price_usd"] - 1) * 100)
            continue
        priced.append((pos, price))
        PRICE_TS[pos["mint"]] = time.time()
    LAST_CHECK["ts"] = time.time()
    # One sell quote per cycle (Jupiter allows about one call a second, shared
    # with the guard): the weakest position the screen still shows under +3%.
    weak = [(p, pr) for p, pr in priced if p["entry_price_usd"] and (pr / p["entry_price_usd"] - 1) * 100 < QUOTE_BELOW_PCT]
    target = min(weak, key=lambda t: t[1] / t[0]["entry_price_usd"])[0]["mint"] if weak and CONFIG.live_trading else None
    for pos, price in priced:
        entry = pos["entry_price_usd"] or price
        peak = max(pos["peak_price_usd"] or entry, price)
        reason, armed = exit_reason(entry, peak, price, bool(pos["trailing_armed"]))
        tp1 = _tp1_done(pos) and not video_profile()
        if not reason and tp1 and (price - entry) / entry * 100 <= BREAK_EVEN_PCT:
            reason = "break_even"
        if not reason and pos["mint"] == target:
            real = await _quote_pnl(pos)
            floor = BREAK_EVEN_PCT if tp1 else CONFIG.stop_loss_pct
            if real is not None and real <= floor:
                logger.info("risk: %s screen %+.1f%% but a sell now gives %+.1f%%: %s",
                            pos["symbol"], (price / entry - 1) * 100, real, "break even" if tp1 else "stop")
                reason = "break_even" if tp1 else "stop_loss"
        if not reason and copywatch.copied_sellers(pos["mint"], pos["entry_ts"] or 0):
            reason = "copy_exit"  # the wallet we copied is out: so are we ("same exit")
        db.update_position(pos["mint"], peak, price, armed)
        if not reason and not tp1 and not video_profile() and (price - entry) / entry * 100 >= TP1_PCT:
            action = await _take_profit(pos, price, (price - entry) / entry * 100)
            if action:
                actions.append(action)
            continue
        if reason:
            action = await _sell_and_close(pos, reason, price, (price - entry) / entry * 100 if entry else 0.0)
            if action:
                actions.append(action)
    return actions


async def flatten_all(reason: str = "manual_flatten") -> tuple[list[dict], int]:
    """Sells every open position. Returns (closed, still_open)."""
    actions = []
    for pos in db.open_positions():
        if pos["mode"] == "pump":
            continue  # fastclimb sells its own positions on the same FLATTEN flag
        try:
            best = dexscreener.best_pair_for_mint(await dexscreener.get_pairs_for_mints([pos["mint"]]), pos["mint"])
            price = float(best["priceUsd"]) if best and best.get("priceUsd") else None
        except Exception:  # noqa: BLE001
            price = None
        price = price or pos["last_price_usd"]  # last known price beats recording a fake 0%
        entry = pos["entry_price_usd"] or price or 0.0
        pnl = (price - entry) / entry * 100 if price and entry else 0.0
        action = await _sell_and_close(pos, reason, price, pnl)
        if action:
            actions.append(action)
    return actions, len([p for p in db.open_positions() if p["mode"] != "pump"])
