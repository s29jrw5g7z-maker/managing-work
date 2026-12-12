"""Guard: the hard kill rules. Runs before any agent votes, and every rule
fails closed: an API error, a 429 or a missing field means reject. RPC is the
ground truth for authorities, holders and the dev balance; RugCheck adds the
rugged flag, LP lock, creator and insider (bundle) networks.

Returns evidence plus a list of steps the dashboard shows on the coin card
("Gevonden -> Rug check -> ...")."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from pathlib import Path

from . import db, jupiter, rpc
from .candidate import Candidate
from .config import CONFIG
from .infra import health, http
from .sources import geckoterminal, rugcheck

logger = logging.getLogger("desk.guard")

LAMPORTS_PER_SOL = 1_000_000_000
TOKEN_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",  # SPL Token
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",  # Token-2022
}
SAFE_TOKEN2022_EXTENSIONS = {
    "metadataPointer", "tokenMetadata", "groupPointer", "groupMemberPointer", "tokenGroup", "tokenGroupMember",
}


class Reject(Exception):
    def __init__(self, rule: str, detail: str):
        super().__init__(f"{rule}: {detail}")
        self.rule = rule
        self.detail = detail


def effective_stack_sol() -> float:
    """Base stack, plus realized profit when compounding (profit only, capped). Losses never
    shrink it below the base, and the daily loss limit keeps using the fixed base stack."""
    base = CONFIG.stack_size_sol
    if not CONFIG.compound:
        return base
    try:
        profit = max(0.0, db.net_pnl_total_sol())
    except Exception:
        return base
    return min(base + profit, base * max(1.0, CONFIG.compound_max_multiple))


def position_size_lamports() -> int:
    return int(effective_stack_sol() * CONFIG.position_size_pct / 100.0 * LAMPORTS_PER_SOL)


def _read_list(path: str) -> set[str]:
    p = Path(path)
    if not p.exists():
        return set()
    return {ln.split("#", 1)[0].strip() for ln in p.read_text().splitlines()} - {""}


def load_denylist() -> set[str]:
    return _read_list(CONFIG.denylist_path)


async def round_trip_loss_pct(mint: str, size: int | None = None, cap_pct: float | None = None) -> float:
    """Quote a buy of our position size (or `size` lamports) and a sell of what it returns."""
    size = size or position_size_lamports()
    cap = CONFIG.max_round_trip_pct if cap_pct is None else cap_pct
    try:
        buy = await jupiter.get_quote(jupiter.SOL_MINT, mint, size)
        tokens = int(buy.get("outAmount") or 0)
        if tokens <= 0 or not buy.get("routePlan"):
            raise Reject("no_buy_route", "Jupiter returned no route")
        sell = await jupiter.get_quote(mint, jupiter.SOL_MINT, tokens)
        sol_back = int(sell.get("outAmount") or 0)
    except Reject:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Reject("no_sell_route", f"{type(exc).__name__}: {exc}".splitlines()[0][:200]) from exc
    if sol_back <= 0 or not sell.get("routePlan"):
        raise Reject("no_sell_route", "Jupiter returned no route back to SOL")
    loss = (1 - sol_back / size) * 100
    if loss > cap:
        raise Reject("round_trip_loss", f"buy+sell loses {loss:.1f}%")
    return loss


_sleep = asyncio.sleep  # tests swap this for a no-op


async def round_trip_twice(mint: str) -> float:
    """The cost check, done twice with a pause between: on 2026-12-09 ForeFork passed one
    quote and a sell 13 seconds after the buy lost 19.5%. Both must pass; the worse counts."""
    first = await round_trip_loss_pct(mint)
    await _sleep(CONFIG.round_trip_recheck_seconds)
    return max(first, await round_trip_loss_pct(mint))


CANDLES_TTL = 60.0


async def above_hour_low_pct(c: Candidate) -> float:
    """How far the price is above the lowest price of the last hour (1-minute candles from
    GeckoTerminal). No pool, no candles or a 429 means we cannot tell, so reject."""
    if not c.pool_address:
        raise Reject("late_entry_unknown", "no pool address")
    try:
        data = await http.cached(f"candles:{c.pool_address}:{c.mint}", CANDLES_TTL,
                                 lambda: geckoterminal.ohlcv(c.pool_address, "minute", aggregate=1, limit=60,
                                                             token=c.mint))
        rows = (data.get("attributes") or {}).get("ohlcv_list") or []
    except Exception as exc:  # noqa: BLE001
        raise Reject("late_entry_unknown", f"{type(exc).__name__}: {exc}".splitlines()[0][:160]) from exc
    lows = [float(r[3]) for r in rows if len(r) >= 5 and r[3]]
    if len(lows) < 10:
        raise Reject("late_entry_unknown", f"only {len(lows)} candles")
    last = float(max(rows, key=lambda r: r[0])[4])
    low = min(lows)
    if low <= 0 or last <= 0:
        raise Reject("late_entry_unknown", "zero price in candles")
    return (last / low - 1) * 100


def rebuy_check(c: Candidate) -> None:
    """A coin we sold before: never back in above the last entry price."""
    last = db.last_entry_price(c.mint)
    if last and c.price_usd and c.price_usd > last:
        raise Reject("rebuy_higher", f"price {c.price_usd / last * 100 - 100:+.0f}% above our last entry")


def bundle_pct(report: dict, supply: float) -> float:
    """Share of supply held by RugCheck's insider networks (wallets funded or
    linked together). A missing field means we cannot tell, so reject."""
    if "graphInsidersDetected" not in report:
        raise Reject("bundles_unknown", "RugCheck report has no insider graph")
    networks = report.get("insiderNetworks")
    if not networks:
        if report.get("graphInsidersDetected"):
            raise Reject("bundles_unknown", "insiders detected but no networks listed")
        return 0.0
    held = 0.0
    for n in networks:
        if n.get("currentHolding") is None:
            raise Reject("bundles_unknown", f"network {n.get('id')} has no currentHolding")
        held += float(n["currentHolding"])
    return held / supply * 100 if supply else 100.0


VAULT_FIELDS = ("liquidityA", "liquidityB", "liquidityAAccount", "liquidityBAccount")


def pool_accounts(report: dict, pool_address: str | None) -> set[str]:
    """Every pool, its vaults and RugCheck's known AMM accounts: they hold the
    coin for the market, not for a person, so they never count as holders."""
    out = set()
    for m in report.get("markets") or []:
        out.update(str(m[k]) for k in ("pubkey", *VAULT_FIELDS) if m.get(k))
    for addr, meta in (report.get("knownAccounts") or {}).items():
        if isinstance(meta, dict) and meta.get("type") == "AMM":
            out.add(addr)
    if pool_address:
        out.add(pool_address)
    return out


def rugcheck_holder_pcts(report: dict, exclude: set[str]) -> list[float] | None:
    """Holder shares (% of supply, largest first) from RugCheck's topHolders, pools
    excluded; None without a usable list."""
    rows = []
    for h in report.get("topHolders") or []:
        if not isinstance(h, dict) or h.get("address") in exclude or h.get("owner") in exclude:
            continue
        try:
            rows.append(float(h["pct"]))
        except (KeyError, TypeError, ValueError):
            return None
    if not rows:
        return None
    return sorted(rows, reverse=True)


def rugcheck_holders(report: dict, exclude: set[str]) -> tuple[float, float] | None:
    """(largest %, top-10 %) from RugCheck's topHolders, pools excluded; None without a usable list."""
    rows = rugcheck_holder_pcts(report, exclude)
    return (rows[0], sum(rows[:10])) if rows else None


def creator_split(pcts: list[float]) -> bool:
    """Top-20 shares nearly equal: one creator spread the supply over many wallets."""
    top = pcts[:20]
    return top[0] > 0 and (top[0] - top[-1]) / top[0] < 0.15


async def mint_check(mint: str) -> float:
    """Mint and freeze authority revoked, known token program, harmless
    extensions only. Returns the supply. Raises Reject (fail closed)."""
    auth = await rpc.get_mint_authorities(mint)
    if auth["mint_authority"] is not None:
        raise Reject("mint_authority_live", str(auth["mint_authority"]))
    if auth["freeze_authority"] is not None:
        raise Reject("freeze_authority_live", str(auth["freeze_authority"]))
    if auth.get("program") not in TOKEN_PROGRAMS:
        raise Reject("unknown_token_program", str(auth.get("program")))
    unsafe = [e for e in auth.get("extensions") or [] if e not in SAFE_TOKEN2022_EXTENSIONS]
    if unsafe:
        raise Reject("token2022_extension", ",".join(str(e) for e in unsafe))
    if not auth.get("supply"):
        raise Reject("supply_unknown", "mint has no supply")
    supply = float(auth["supply"])
    return supply


async def check(c: Candidate, steps: list[str]) -> dict:
    ev: dict = {}

    # 1. Market numbers already fetched by discovery.
    if not c.price_usd:
        raise Reject("price_unknown", "no USD price for the pair")
    if c.liquidity_usd is None or c.liquidity_usd < CONFIG.min_liquidity_usd:
        raise Reject("min_liquidity", f"liquidity ${c.liquidity_usd}")
    if c.volume_h24_usd is None or c.volume_h24_usd < CONFIG.min_volume_h24_usd:
        raise Reject("min_volume_h24", f"24h volume ${c.volume_h24_usd}")
    if c.trades_h24 is None or c.trades_h24 < CONFIG.min_trades_h24:
        raise Reject("min_trades_h24", f"24h trades {c.trades_h24}")
    # No buying at the top of a 5-minute spike. On 2026-12-09 most live losses
    # were stops hit 1-5 minutes after the buy (BITCAT three times), the coin
    # falling back from the jump that made it look hot. A soft reject: the coin
    # comes back after 5 minutes, when the spike has settled or kept going.
    if c.price_change_m5_pct is None:
        raise Reject("price_change_unknown", "no 5-minute price change")
    if c.price_change_m5_pct >= CONFIG.max_chase_m5_pct:
        raise Reject("chasing_pump", f"+{c.price_change_m5_pct:.0f}% in 5 minutes")
    if c.price_change_h1_pct is None:
        raise Reject("price_change_unknown", "no 1-hour price change")
    if c.price_change_h1_pct > CONFIG.max_rise_h1_pct:
        raise Reject("late_entry", f"+{c.price_change_h1_pct:.0f}% in 1 hour")
    rebuy_check(c)
    if c.market_cap_usd and c.liquidity_usd:
        ratio = c.market_cap_usd / c.liquidity_usd
        if ratio > CONFIG.max_mcap_liquidity_ratio:
            raise Reject("mcap_liquidity_ratio", f"ratio {ratio:.0f}")
        ev["mcap_liquidity_ratio"] = ratio
    ev.update(liquidity_usd=c.liquidity_usd, volume_h24_usd=c.volume_h24_usd, trades_h24=c.trades_h24)
    steps.append(f"Markt ok: liq ${c.liquidity_usd:,.0f}, {c.trades_h24} trades/24u")

    # 2. Mint: authorities revoked, known token program, harmless extensions only.
    supply = await mint_check(c.mint)
    steps.append("Mint en freeze uit")

    # 3. RugCheck: rugged flag and LP lock of the pool we would trade on.
    try:
        report = await rugcheck.get_report(c.mint)
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}".splitlines()[0][:200]
        health.fail("RugCheck (HOLD, DEV)", detail)
        raise Reject("rugcheck_unavailable", detail) from exc
    health.ok("RugCheck (HOLD, DEV)")
    if report.get("rugged"):
        raise Reject("rugged", "RugCheck marks this token as rugged")
    markets = report.get("markets") or []
    pool = next((m for m in markets if m.get("pubkey") == c.pool_address), None)
    lp_locked = ((pool or {}).get("lp") or {}).get("lpLockedPct")
    if lp_locked is None:
        raise Reject("lp_lock_unknown", f"pool {c.pool_address} not in RugCheck markets")
    if lp_locked < CONFIG.min_lp_locked_pct:
        raise Reject("lp_not_locked", f"LP {lp_locked:.0f}% locked")
    ev["lp_locked_pct"] = lp_locked
    ev["rugcheck_score"] = report.get("score")

    # 4. Holders (every pool and its vaults excluded by owner). The RPC list and RugCheck's
    # own list are both read; the stricter counts. Free RPCs refuse the holder read for
    # Token-2022 mints (every new pump coin): then RugCheck's list alone decides. Without
    # either list the check fails closed.
    exclude = pool_accounts(report, c.pool_address)
    rc_pcts = rugcheck_holder_pcts(report, exclude)
    try:
        holders = await rpc.get_largest_holders(c.mint, exclude_owners=exclude)
    except rpc.RPCError as exc:
        health.fail("RPC houders (HOLD)", f"{type(exc).__name__}: {exc}".splitlines()[0][:160])
        if rc_pcts is None:
            raise
        logger.info("holders %s: RPC refused (%s), RugCheck's list decides", c.symbol, rpc.safe_reason(exc))
        holders = None
    except Exception as exc:
        health.fail("RPC houders (HOLD)", f"{type(exc).__name__}: {exc}".splitlines()[0][:160])
        raise
    else:
        health.ok("RPC houders (HOLD)")
    if holders is None:
        pcts, checked = rc_pcts, "RugCheck"
        largest, top10 = pcts[0], sum(pcts[:10])
    else:
        if not holders:
            raise Reject("holders_unknown", "RPC returned no holders outside the pools")
        pcts = sorted((float(h["amount"]) / supply * 100 for h in holders), reverse=True)
        largest, top10 = pcts[0], sum(pcts[:10])
        checked = "RPC"
        # Cross-check with RugCheck's own holder list; the stricter of the two counts.
        if rc_pcts is not None:
            rc_largest, rc_top10 = rc_pcts[0], sum(rc_pcts[:10])
            if rc_largest - largest >= 1.0 or rc_top10 - top10 >= 3.0:
                logger.warning("holders %s: RPC largest %.2f%% top-10 %.2f%% (%d accounts), RugCheck %.2f%% / %.2f%%",
                               c.symbol, largest, top10, len(holders), rc_largest, rc_top10)
            largest, top10 = max(largest, rc_largest), max(top10, rc_top10)
            checked = "RPC+RugCheck"
    if largest > CONFIG.max_single_holder_pct:
        raise Reject("single_holder", f"largest holder {largest:.1f}%")
    if top10 > CONFIG.max_top10_holder_pct:
        raise Reject("top10_holders", f"top-10 {top10:.1f}%")
    if c.age_seconds is not None and c.age_seconds < 3600 and len(pcts) >= 10 and creator_split(pcts):
        raise Reject("creator_split", "top-20 balances nearly equal on a <1h-old token")
    ev.update(largest_holder_pct=largest, top10_pct=top10, holder_count=len(pcts),
              holders_total=report.get("totalHolders"), holders_checked=checked)

    # 5. Dev and bundles.
    creator = report.get("creator")
    if not creator:
        raise Reject("creator_unknown", "RugCheck report has no creator")
    if creator in load_denylist():
        raise Reject("known_rug_deployer", creator)
    dev = (await rpc.get_token_balance_raw(creator, c.mint)) / supply * 100
    try:  # RugCheck's own count of the creator's tokens; the larger one counts
        dev = max(dev, float(report.get("creatorBalance") or 0) / supply * 100)
    except (TypeError, ValueError):
        pass
    if dev > CONFIG.max_dev_holder_pct:
        raise Reject("dev_holder_pct", f"dev holds {dev:.1f}%")
    bundles = bundle_pct(report, supply)
    if bundles > CONFIG.max_bundle_pct:
        raise Reject("bundles", f"bundled wallets hold {bundles:.1f}%")
    ev.update(creator=creator, dev_pct=dev, bundle_pct=bundles,
              insider_networks=len(report.get("insiderNetworks") or []))
    steps.append(f"Rug check: dev {dev:.1f}%, bundles {bundles:.1f}%, top-10 {top10:.0f}%, LP {lp_locked:.0f}% lock")

    # 6. Not at the top of a run: price close to the hour's low.
    above = await above_hour_low_pct(c)
    if above > CONFIG.max_above_1h_low_pct:
        raise Reject("late_entry", f"+{above:.0f}% above the 1-hour low")
    ev["above_1h_low_pct"] = above
    steps.append(f"Instap: {above:.0f}% boven het laagste punt van het uur")

    # 7. Can we get out again, cheaply, twice in a row?
    ev["round_trip_loss_pct"] = await round_trip_twice(c.mint)
    steps.append(f"Verkoopbaar: heen en terug {ev['round_trip_loss_pct']:.1f}% kosten (2x gemeten)")
    return ev


_tally: Counter = Counter()
_tally_since = [time.monotonic()]
TALLY_EVERY_SECONDS = 600


def _count(outcome: str) -> None:
    """Every 10 minutes one log line: how many coins passed and why the rest were rejected."""
    _tally[outcome] += 1
    if time.monotonic() - _tally_since[0] >= TALLY_EVERY_SECONDS:
        logger.info("guard last 10 min: %s", dict(_tally.most_common()))
        _tally.clear()
        _tally_since[0] = time.monotonic()


async def run(c: Candidate) -> tuple[dict | None, list[str], str | None]:
    """(evidence, steps, reject_reason). Evidence is None on any rejection;
    every outcome is logged."""
    steps = ["Gevonden"]
    try:
        ev = await check(c, steps)
    except Reject as exc:
        db.log_decision(c.mint, "guard", "reject", reason=exc.rule, detail={"detail": exc.detail})
        _count(exc.rule)
        return None, steps, f"{exc.rule}: {exc.detail}"
    except Exception as exc:  # noqa: BLE001  fail closed
        reason = f"{type(exc).__name__}: {exc}".splitlines()[0].rstrip(": ")[:200]
        logger.warning("guard error on %s, rejecting: %s", c.mint, reason)
        db.log_decision(c.mint, "guard", "error", reason=reason)
        _count("error")
        return None, steps, f"error: {reason}"
    db.log_decision(c.mint, "guard", "pass", detail=ev)
    _count("PASS")
    return ev, steps, None
