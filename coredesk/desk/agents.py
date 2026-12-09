"""The eight agents from the videos: FEED, RANK, SURGE, ALPHA, COPY, HOLD,
WHALE, DEV. Each one looks at the same frozen data and votes yes, no or
abstain with a short note. An agent without a real data source abstains; it
never invents a yes. The core (core.py) counts the votes."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from . import helius, rpc, scout
from .candidate import Candidate
from .config import CONFIG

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
    """The latest swaps in the coin's pool, shared by ALPHA and WHALE.
    Returns (flow, "") or (None, reason); without data both abstain."""
    if not helius.api_key():
        return None, "niet gekoppeld (Helius-key nodig)"
    if not c.pool_address:
        return None, "geen pool-adres"
    try:
        rows = await helius.pool_history(c.pool_address, CONFIG.swaps_sample)
    except Exception as exc:  # noqa: BLE001  no data is not a yes
        logger.info("swap history failed for %s: %s", c.symbol, exc if isinstance(exc, helius.HeliusError)
                    else type(exc).__name__)
        return None, "Helius fout"
    return helius.flow_from(rows, c.mint), ""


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
    note = f"{len(wb)} grote kopers {buy_sol:.1f} SOL, {len(ws)} grote verkopers {sell_sol:.1f} SOL"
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
    try:
        balances = await asyncio.gather(*(rpc.get_token_balance_raw(w, c.mint) for w in watched))
    except Exception as exc:  # noqa: BLE001  unknown is not a yes
        logger.info("COPY: balance lookup failed for a wallet: %s", type(exc).__name__)
        return vote("COPY", "abstain", "RPC fout bij wallet-check")
    holders = [w for w, b in zip(watched, balances) if b > 0]
    bought = airdropped = 0
    for w in holders:
        try:
            if await rpc.wallet_bought(w, c.mint):
                bought += 1
            else:
                airdropped += 1
        except Exception as exc:  # noqa: BLE001  can't verify: not counted
            # the RPC's own error text (code and message, never the URL) says why
            logger.info("COPY: buy check failed: %s %s", type(exc).__name__, str(exc)[:160])
            airdropped += 1
    extra = f", {airdropped} niet zelf gekocht (genegeerd)" if airdropped else ""
    if bought:
        return vote("COPY", "yes", f"{bought}/{len(watched)} gevolgde wallets kochten erin{extra}")
    return vote("COPY", "abstain", f"0/{len(watched)} gevolgde wallets kochten{extra}")


def hold(ev: dict) -> dict:
    top10, largest = ev.get("top10_pct"), ev.get("largest_holder_pct")
    if top10 is None or largest is None:
        return vote("HOLD", "abstain", "geen holderdata")
    note = f"top10 {top10:.0f}%, grootste {largest:.1f}%"
    # The guard already rejected anything above the caps; HOLD only says yes when it is clearly spread.
    if top10 <= CONFIG.max_top10_holder_pct * 0.75 and largest <= CONFIG.max_single_holder_pct * 0.5:
        return vote("HOLD", "yes", note)
    return vote("HOLD", "abstain", note)


def dev(ev: dict) -> dict:
    d, b = ev.get("dev_pct"), ev.get("bundle_pct")
    if d is None or b is None:
        return vote("DEV", "abstain", "geen dev/bundle data")
    note = f"dev {d:.1f}%, bundles {b:.1f}%"
    if d <= CONFIG.max_dev_holder_pct / 2 and b <= CONFIG.max_bundle_pct / 3:
        return vote("DEV", "yes", note)
    return vote("DEV", "abstain", note)


async def run_all(c: Candidate, ev: dict) -> list[dict]:
    flow, why = await swap_flow(c)
    return [feed(c), rank(c), surge(c), alpha(flow, why), await copy(c), hold(ev), whale(flow, why), dev(ev)]
