"""The eight agents from the videos: FEED, RANK, SURGE, ALPHA, COPY, HOLD,
WHALE, DEV. Each one looks at the same frozen data and votes yes, no or
abstain with a short note. An agent without a real data source abstains; it
never invents a yes. The core (core.py) counts the votes."""
from __future__ import annotations

import asyncio
import logging
import time

from . import helius, rpc, scout, swaps
from .sources import geckoterminal
from .candidate import Candidate
from .config import CONFIG
from .infra import health, http

logger = logging.getLogger("desk.agents")

AGENTS = ["FEED", "RANK", "SURGE", "ALPHA", "COPY", "HOLD", "WHALE", "DEV"]
ROLES = {
    "FEED": "nieuwe pairs, koopdruk",
    "RANK": "trending / volume-rang",
    "SURGE": "volume-piek 5 min",
    "ALPHA": "brede groep kopers",
    "COPY": "wallets die jij volgt",
    "HOLD": "verdeling holders",
    "WHALE": "grote kopers",
    "DEV": "dev en bundles",
}


def vote(agent: str, v: str, note: str) -> dict:
    return {"agent": agent, "vote": v, "note": note}


def feed(c: Candidate) -> dict:
    age_h = (c.age_seconds or 0) / 3600
    buys, sells = c.buys_h1, c.sells_h1
    if buys is None or sells is None:
        return vote("FEED", "abstain", f"{age_h:.1f}u oud, geen 1u-trades")
    if sells and buys < 0.5 * sells:
        return vote("FEED", "no", f"{age_h:.1f}u oud, {buys} kopen / {sells} verkopen")
    if buys >= 1.2 * sells and buys > 0:
        return vote("FEED", "yes", f"{age_h:.1f}u oud, {buys} kopen / {sells} verkopen")
    return vote("FEED", "abstain", f"{age_h:.1f}u oud, {buys}/{sells}")


VOLUME_TOP_N = 10


def rank(c: Candidate) -> dict:
    r = scout.TRENDING_RANK.get(c.mint)
    if r is not None and r <= CONFIG.trend_top_n:
        return vote("RANK", "yes", f"trending #{r}")
    vr = scout.volume_rank(c.mint)
    if vr is not None:
        pos, of = vr
        if pos <= VOLUME_TOP_N:
            return vote("RANK", "yes", f"volume #{pos} van {of} munten (1u)")
        return vote("RANK", "abstain", f"volume #{pos} van {of} munten (1u)")
    return vote("RANK", "abstain", "niet in trending" if r is None else f"trending #{r}")


def surge(c: Candidate) -> dict:
    m5, h1 = c.volume_m5_usd, c.volume_h1_usd
    if m5 is None or not h1:
        return vote("SURGE", "abstain", "geen 5m/1u volume")
    x = m5 / (h1 / 12)
    if x >= CONFIG.volume_spike_x:
        return vote("SURGE", "yes", f"vol {x:.1f}x / 5m")
    if x < CONFIG.volume_fade_x:
        return vote("SURGE", "no", f"vol zakt {x:.1f}x / 5m")
    return vote("SURGE", "abstain", f"vol {x:.1f}x / 5m")


async def swap_flow(c: Candidate) -> tuple[helius.Flow | None, str]:
    """The latest swaps in the coin's pool, shared by ALPHA and WHALE, from
    GeckoTerminal (free, no key; Helius was replaced on 2026-12-11).
    Returns (flow, "") or (None, reason); without data both abstain."""
    if not c.pool_address:
        return None, "geen pool-adres"
    try:
        rows = await swaps.pool_trades(c.pool_address)
    except Exception as exc:  # noqa: BLE001  no data is not a yes
        msg = "429, even pauze" if isinstance(exc, geckoterminal.Backoff) else type(exc).__name__
        logger.info("swap history failed for %s: %s", c.symbol, msg)
        health.fail("GeckoTerminal swaps (ALPHA, WHALE)", msg)
        return None, f"swapdata fout ({msg})"
    health.ok("GeckoTerminal swaps (ALPHA, WHALE)")
    return swaps.flow_from_trades(rows, c.mint, CONFIG.swaps_sample), ""


def alpha(flow: helius.Flow | None, why: str = "") -> dict:
    """Many different wallets buying, not three wallets pumping it."""
    if flow is None:
        return vote("ALPHA", "abstain", why)
    if flow.swaps < CONFIG.alpha_min_swaps:
        return vote("ALPHA", "abstain", f"te weinig swaps ({flow.swaps})")
    total = sum(flow.buys.values())
    n = len(flow.buys)
    top3 = 100 * sum(sorted(flow.buys.values(), reverse=True)[:3]) / total if total else 100.0
    note = f"{n} kopers, top-3 {top3:.0f}% van kopen ({flow.swaps} swaps)"
    if n < CONFIG.alpha_no_buyers or top3 >= CONFIG.alpha_no_top3_pct:
        return vote("ALPHA", "no", note)
    if n >= CONFIG.alpha_yes_buyers and top3 <= CONFIG.alpha_yes_top3_pct:
        return vote("ALPHA", "yes", note)
    return vote("ALPHA", "abstain", note)


def whale(flow: helius.Flow | None, why: str = "") -> dict:
    """Wallets that put at least WHALE_MIN_SOL in (or took it out)."""
    if flow is None:
        return vote("WHALE", "abstain", why)
    big = CONFIG.whale_min_sol
    wb = {w: v for w, v in flow.buys.items() if v >= big}
    ws = {w: v for w, v in flow.sells.items() if v >= big}
    buy_sol, sell_sol = sum(wb.values()), sum(ws.values())
    biggest = max(flow.buys.values(), default=0.0)
    span = f" in {flow.span_s / 60:.0f} min" if flow.span_s else ""
    note = (f"{len(wb)} grote kopers (≥{big:g} SOL) {buy_sol:.1f} SOL, {len(ws)} grote verkopers {sell_sol:.1f} SOL; "
            f"grootste koper {biggest:.2f} SOL, {flow.swaps} swaps{span}")
    if ws and sell_sol >= 2 * buy_sol:
        return vote("WHALE", "no", note)
    if len(wb) >= CONFIG.whale_min_buyers and buy_sol >= 1.5 * sell_sol:
        return vote("WHALE", "yes", note)
    return vote("WHALE", "abstain", note)


COPY_MAX_CHECKED = 30  # every wallet the user follows is checked (the dashboard caps the list at 30)


def load_copy_wallets() -> list[str]:
    from . import copywallets
    return copywallets.addresses()


async def copy(c: Candidate) -> dict:
    """Yes when a followed wallet bought the coin itself. Holding alone is not
    enough: scammers airdrop coins into well-known wallets to fake interest."""
    wallets = load_copy_wallets()
    if not wallets:
        return vote("COPY", "abstain", "geen wallets in config/copy_wallets.txt")
    from . import copywallets, copywatch
    seen = copywatch.recent_buyers(c.mint)  # the watcher saw the buy happen: no RPC needed
    if seen:
        names = {e["address"]: e["label"] for e in copywallets.entries()}
        who = ", ".join(names.get(w) or f"{w[:4]}…{w[-4:]}" for w in seen[:3])
        return vote("COPY", "yes", f"{who} kocht dit live ({len(seen)} gevolgde wallet{'s' if len(seen) > 1 else ''})")
    watched = wallets[:COPY_MAX_CHECKED]
    # One holdings list per wallet, shared by every coin checked in the next HOLDINGS_TTL seconds
    # (2026-12-09 audit: 12 RPC calls per coin, and one failing wallet failed the whole vote).
    lists = await asyncio.gather(*(wallet_mints(w) for w in watched), return_exceptions=True)
    failed = sum(1 for x in lists if isinstance(x, BaseException))
    if failed:
        first = next(x for x in lists if isinstance(x, BaseException))
        logger.info("COPY: %d/%d wallets unreadable: %s %s", failed, len(watched), type(first).__name__,
                    str(first)[:160])
        health.fail("RPC wallet-check (COPY)", f"{failed}/{len(watched)} wallets: {str(first)[:120]}")
    else:
        health.ok("RPC wallet-check (COPY)")
    if failed == len(watched):
        return vote("COPY", "abstain", f"RPC fout: geen van de {len(watched)} wallets te lezen")
    holders = [w for w, m in zip(watched, lists) if not isinstance(m, BaseException) and c.mint in m]
    bought = airdropped = 0
    for w in holders:
        try:
            if await bought_cached(w, c.mint):
                bought += 1
            else:
                airdropped += 1
        except Exception as exc:  # noqa: BLE001  can't verify: not counted
            # the RPC's own error text (code and message, never the URL) says why
            logger.info("COPY: buy check failed: %s %s", type(exc).__name__, str(exc)[:160])
            airdropped += 1
    extra = f", {airdropped} niet zelf gekocht (genegeerd)" if airdropped else ""
    extra += f", {failed} niet te lezen" if failed else ""
    read = len(watched) - failed
    if len(wallets) > len(watched):  # say how many of the list were really checked for this coin
        extra += f" ({read} van {len(wallets)} op de lijst gecontroleerd)"
    if bought:
        return vote("COPY", "yes", f"{bought}/{read} gevolgde wallets kochten erin{extra}")
    return vote("COPY", "abstain", f"geen van {read} gevolgde wallets heeft deze munt{extra}")


HOLDINGS_TTL = 30.0


async def wallet_mints(owner: str) -> set[str]:
    """Mints `owner` holds a balance of (both token programs), cached for HOLDINGS_TTL."""
    async def fetch() -> set[str]:
        return {a["mint"] for a in await rpc.get_token_accounts(owner) if a["amount"] > 0}
    return await http.cached(f"holdings:{owner}", HOLDINGS_TTL, fetch)


async def bought_cached(owner: str, mint: str) -> bool:
    """rpc.wallet_bought, remembered: a purchase stays a purchase (1 hour), a no is asked again after 2 minutes."""
    key = f"bought:{owner}:{mint}"
    hit = BOUGHT.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < (3600 if hit[1] else 120):
        return hit[1]
    result = await rpc.wallet_bought(owner, mint)
    if len(BOUGHT) > 2000:
        BOUGHT.clear()
    BOUGHT[key] = (now, result)
    return result


BOUGHT: dict[str, tuple[float, bool]] = {}


def hold(ev: dict) -> dict:
    top10, largest = ev.get("top10_pct"), ev.get("largest_holder_pct")
    if top10 is None or largest is None:
        return vote("HOLD", "abstain", "geen holderdata")
    note = f"top10 {top10:.1f}%, grootste {largest:.1f}%"
    if ev.get("holders_total"):
        note += f" ({ev['holders_total']:,} houders)".replace(",", ".")
    # The guard already rejected anything above the caps; HOLD only says yes when it is clearly spread.
    if top10 <= CONFIG.max_top10_holder_pct * 0.75 and largest <= CONFIG.max_single_holder_pct * 0.5:
        return vote("HOLD", "yes", note)
    return vote("HOLD", "abstain", note)


def dev(ev: dict) -> dict:
    d, b = ev.get("dev_pct"), ev.get("bundle_pct")
    if d is None or b is None:
        return vote("DEV", "abstain", "geen dev/bundle data")
    dev_txt = "dev heeft niets meer (0%)" if d == 0 else f"dev {d:.1f}%"
    nets = ev.get("insider_networks")
    bundle_txt = "geen bundels gevonden" if b == 0 and not nets else f"bundles {b:.1f}% ({nets or 0} netwerken)"
    note = f"{dev_txt}, {bundle_txt}"
    if d <= CONFIG.max_dev_holder_pct / 2 and b <= CONFIG.max_bundle_pct / 3:
        return vote("DEV", "yes", note)
    return vote("DEV", "abstain", note)


def _guarded(name: str, fn, *args) -> dict:
    """One agent's vote; a bug or bad data in one agent is an abstain with the
    reason logged, never a crash of the whole desk pass (2026-12-09 audit)."""
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s failed: %s %s", name, type(exc).__name__, str(exc)[:160])
        return vote(name, "abstain", f"fout: {type(exc).__name__}")


async def _guarded_async(name: str, coro) -> dict:
    try:
        return await coro
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s failed: %s %s", name, type(exc).__name__, str(exc)[:160])
        return vote(name, "abstain", f"fout: {type(exc).__name__}")


async def run_all(c: Candidate, ev: dict) -> list[dict]:
    """All eight votes. The two network agents (the swap flow for ALPHA/WHALE, and
    COPY's wallet check) run at the same time instead of one after the other."""
    async def flow_or_reason():
        try:
            return await swap_flow(c)
        except Exception as exc:  # noqa: BLE001
            logger.warning("swap flow failed for %s: %s", c.symbol, type(exc).__name__)
            return None, f"fout: {type(exc).__name__}"

    (flow, why), copy_vote = await asyncio.gather(flow_or_reason(), _guarded_async("COPY", copy(c)))
    return [_guarded("FEED", feed, c), _guarded("RANK", rank, c), _guarded("SURGE", surge, c),
            _guarded("ALPHA", alpha, flow, why), copy_vote, _guarded("HOLD", hold, ev),
            _guarded("WHALE", whale, flow, why), _guarded("DEV", dev, ev)]
