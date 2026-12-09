"""Discovery: PumpPortal migrations plus GeckoTerminal new and trending pools,
enriched by DexScreener. Only pairs inside the age and market-cap window come
out. Any enrichment error drops the batch instead of passing on partial
data.

New pools and migrations are seconds old when they are seen, far below the
minimum age, so both wait in PENDING and are looked up again once they are
old enough. Trending pools are already in the window and are looked up at
once. GeckoTerminal shares its keyless rate limit with every app on the
host's IP, so trending is fetched once a minute (alternating 5m and 1h)
while new pools are fetched every pass."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime

from . import db
from .candidate import Candidate
from .config import CONFIG
from .sources import dexscreener, geckoterminal

logger = logging.getLogger("desk.scout")

# mint -> rank (1 = hottest) from the last GeckoTerminal trending pass. Read by RANK.
TRENDING_RANK: dict[str, int] = {}

# mint -> (seen_ts, 1h volume USD) of every in-window coin the scout saw. RANK falls back to
# this when GeckoTerminal's trending list is missing (Railway's IP is often 429'd there).
VOLUME_SEEN: dict[str, tuple[float, float]] = {}
VOLUME_WINDOW_SECONDS = 1800
VOLUME_MIN_FIELD = 20  # fewer coins than this seen: a rank says too little


def volume_rank(mint: str, now: float | None = None) -> tuple[int, int] | None:
    """(rank, field size) of this coin by 1h volume among coins seen in the last 30 minutes."""
    now = time.time() if now is None else now
    for m in [m for m, (ts, _) in VOLUME_SEEN.items() if now - ts > VOLUME_WINDOW_SECONDS]:
        VOLUME_SEEN.pop(m, None)
    if mint not in VOLUME_SEEN or len(VOLUME_SEEN) < VOLUME_MIN_FIELD:
        return None
    mine = VOLUME_SEEN[mint][1]
    return 1 + sum(1 for _, v in VOLUME_SEEN.values() if v > mine), len(VOLUME_SEEN)

# Migrated mints arrive at age ~0, below the minimum age. They wait here and
# are re-checked until they enter the window or grow too old.
# mint -> [first_seen_ts, last_checked_ts]
PENDING: dict[str, list[float]] = {}
PENDING_SOURCE: dict[str, str] = {}     # mint -> source label (default: migration)
PENDING_MAX = 6000
PENDING_RECHECK_SECONDS = 300
PENDING_GIVE_UP_SECONDS = 6 * 3600
# Most fresh pools never reach the market-cap floor; stop re-checking them sooner.
NEW_POOL_GIVE_UP_SECONDS = 2 * 3600
DUE_PER_PASS = 150                      # 5 DexScreener calls of 30 mints
MIGRATION = "pumpportal_migration"
NEW_POOL = "geckoterminal_new"
DEX = "dexscreener"
RETRY = "retry"
RETRY_GIVE_UP_SECONDS = 2 * 3600
_retry_since: dict[str, float] = {}
DEX_EVERY_SECONDS = 20  # 3 lists in turn: each list once a minute (limit 60/min)
_dex_state = {"last": 0.0, "turn": 0}
PENDING_SAVE_EVERY_SECONDS = 30
_save_state = {"last": 0.0}

NEW_POOLS_EVERY_SECONDS = 20
TRENDING_EVERY_SECONDS = 60
TRENDING_DURATIONS = ("5m", "1h")
_trending_state = {"last": 0.0, "turn": 0}
_new_pools_state = {"last": 0.0}

# Log a scan row at most once per mint per cooldown, not every pass.
_last_logged: dict[str, float] = {}


def build_candidate(mint: str, source: str, pair: dict) -> Candidate | None:
    base = pair.get("baseToken", {})
    if base.get("address") != mint:
        return None
    liquidity = (pair.get("liquidity") or {}).get("usd")
    market_cap = pair.get("marketCap") or pair.get("fdv")
    volume = pair.get("volume") or {}
    txns = pair.get("txns") or {}
    h1, h24 = txns.get("h1") or {}, txns.get("h24") or {}
    created_ms = pair.get("pairCreatedAt")

    def f(v):
        return float(v) if v is not None else None

    return Candidate(
        mint=mint, symbol=base.get("symbol", ""), name=base.get("name", ""), source=source,
        discovered_ts=time.time(),
        pair_created_ts=(created_ms / 1000.0) if created_ms else None,
        market_cap_usd=f(market_cap) if market_cap else None,
        liquidity_usd=f(liquidity) if liquidity else None,
        volume_h1_usd=f(volume.get("h1")), volume_m5_usd=f(volume.get("m5")), volume_h24_usd=f(volume.get("h24")),
        price_usd=float(pair["priceUsd"]) if pair.get("priceUsd") else None,
        price_change_m5_pct=f((pair.get("priceChange") or {}).get("m5")),
        price_change_h1_pct=f((pair.get("priceChange") or {}).get("h1")),
        buys_h1=h1.get("buys"), sells_h1=h1.get("sells"), buys_h24=h24.get("buys"), sells_h24=h24.get("sells"),
        pool_address=pair.get("pairAddress"), dex=pair.get("dexId"), raw=pair,
    )


def in_window(c: Candidate) -> bool:
    age = c.age_seconds
    if age is None or not (CONFIG.min_age_seconds <= age <= CONFIG.max_age_seconds):
        return False
    mc = c.market_cap_usd
    return mc is not None and CONFIG.min_market_cap_usd <= mc <= CONFIG.max_market_cap_usd


_copy_told: dict[str, float] = {}


async def enrich(mints: list[str], source: str) -> list[Candidate]:
    if not mints:
        return []
    try:
        pairs = await dexscreener.get_pairs_for_mints(mints)
    except Exception as exc:  # noqa: BLE001
        logger.warning("dexscreener failed, dropping %d mints: %s", len(mints), exc)
        return []
    out = []
    for mint in mints:
        best = dexscreener.best_pair_for_mint(pairs, mint)
        cand = build_candidate(mint, source, best) if best else None
        if cand is None:
            continue
        now = time.time()
        if now - _last_logged.get(mint, 0.0) >= CONFIG.reject_cooldown_seconds:
            _last_logged[mint] = now
            db.log_scan(cand.mint, cand.symbol, source, cand.age_seconds, cand.market_cap_usd,
                        cand.liquidity_usd, cand.to_snapshot())
        if in_window(cand):
            if cand.volume_h1_usd is not None:
                VOLUME_SEEN[mint] = (now, cand.volume_h1_usd)
            out.append(cand)
        elif source == COPY_SOURCE and now - _copy_told.get(mint, 0.0) >= CONFIG.reject_cooldown_seconds:
            _copy_told[mint] = now  # say once why a copied coin is not checked (yet)
            age, mc = cand.age_seconds, cand.market_cap_usd
            why = ("te jong, opnieuw over 5 min" if age is not None and age < CONFIG.min_age_seconds
                   else f"marktwaarde ${mc:,.0f} buiten ${CONFIG.min_market_cap_usd:,.0f}-${CONFIG.max_market_cap_usd:,.0f}"
                   if mc is not None else "geen marktwaarde")
            db.log_event("copy", f"${cand.symbol or mint[:6]} niet gekocht: {why}", mint, cand.symbol, {"why": why})
    return out


def _mints_from_pools(pools: list[dict]) -> list[str]:
    mints = []
    for p in pools:
        token_id = ((p.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id", "")
        if token_id.startswith("solana_"):
            mints.append(token_id.split("_", 1)[1])
    return list(dict.fromkeys(mints))


def _created_ts(pool: dict, now: float) -> float:
    """Pool creation time from GeckoTerminal, else now (a pool is new when we see it)."""
    raw = (pool.get("attributes") or {}).get("pool_created_at")
    if raw:
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            if ts <= now:
                return ts
        except ValueError:
            pass
    return now


COPY_SOURCE = "copy_wallet"   # a followed wallet just bought it: checked before anything else


def add_pending(mint: str, source: str, first_seen: float) -> None:
    if mint in PENDING:
        if source == COPY_SOURCE and PENDING_SOURCE.get(mint) != COPY_SOURCE:
            PENDING[mint] = [min(PENDING[mint][0], first_seen), 0.0]   # due now, first in line
            PENDING_SOURCE[mint] = source
        return
    PENDING[mint] = [first_seen, 0.0]
    PENDING_SOURCE[mint] = source


def _trim_pending() -> None:
    while len(PENDING) > PENDING_MAX:  # dicts keep insertion order: drop the oldest
        mint = next(iter(PENDING))
        del PENDING[mint]
        PENDING_SOURCE.pop(mint, None)


async def poll_once(now: float | None = None) -> list[Candidate]:
    now = time.time() if now is None else now
    new: list[dict] = []
    if now - _new_pools_state["last"] >= NEW_POOLS_EVERY_SECONDS and not geckoterminal.paused():
        _new_pools_state["last"] = now
        try:
            new = await geckoterminal.new_pools()
        except Exception as exc:  # noqa: BLE001
            (logger.info if isinstance(exc, geckoterminal.Backoff) else logger.warning)(
                "geckoterminal new_pools failed: %s", exc)
    for pool in new:  # too young to judge now: wait in PENDING until old enough
        for mint in _mints_from_pools([pool]):
            add_pending(mint, NEW_POOL, _created_ts(pool, now))
    _trim_pending()

    if now - _trending_state["last"] < TRENDING_EVERY_SECONDS or geckoterminal.paused():
        return []
    duration = TRENDING_DURATIONS[_trending_state["turn"] % len(TRENDING_DURATIONS)]
    _trending_state["turn"] += 1
    _trending_state["last"] = now
    try:
        trending = await geckoterminal.trending_pools(duration)
    except Exception as exc:  # noqa: BLE001
        (logger.info if isinstance(exc, geckoterminal.Backoff) else logger.warning)(
            "geckoterminal trending failed: %s", exc)
        return []
    mints = _mints_from_pools(trending)
    TRENDING_RANK.clear()
    TRENDING_RANK.update({m: i + 1 for i, m in enumerate(mints)})
    return await enrich(mints, "geckoterminal")


def requeue(mint: str, after_seconds: float, now: float | None = None) -> bool:
    """Look at a checked coin again after `after_seconds` (it has to pass every
    check again). A coin is retried for at most RETRY_GIVE_UP_SECONDS."""
    now = time.time() if now is None else now
    since = _retry_since.setdefault(mint, now)
    if now - since > RETRY_GIVE_UP_SECONDS or mint in PENDING:
        return False
    # due once now - last >= PENDING_RECHECK_SECONDS, i.e. after `after_seconds`
    PENDING[mint] = [now - CONFIG.min_age_seconds, now + after_seconds - PENDING_RECHECK_SECONDS]
    PENDING_SOURCE[mint] = RETRY
    if len(_retry_since) > PENDING_MAX:
        for old in [m for m, t in _retry_since.items() if now - t > RETRY_GIVE_UP_SECONDS]:
            del _retry_since[old]
    _trim_pending()
    return True


def _give_up_after(mint: str) -> float:
    source = PENDING_SOURCE.get(mint)
    if source == RETRY:
        return RETRY_GIVE_UP_SECONDS + CONFIG.min_age_seconds
    return NEW_POOL_GIVE_UP_SECONDS if source in (NEW_POOL, DEX) else PENDING_GIVE_UP_SECONDS


async def poll_dexscreener(now: float | None = None) -> None:
    """Once a minute, one DexScreener list (profiles, latest boosts, top boosts in
    turn) into PENDING, due at once; too-young or out-of-window coins are simply
    looked up again later like any pending mint."""
    now = time.time() if now is None else now
    if now - _dex_state["last"] < DEX_EVERY_SECONDS:
        return
    _dex_state["last"] = now
    path = dexscreener.DISCOVERY_PATHS[_dex_state["turn"] % len(dexscreener.DISCOVERY_PATHS)]
    _dex_state["turn"] += 1
    try:
        mints = await dexscreener.discovered_mints(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("dexscreener %s failed: %s", path, exc)
        return
    for mint in mints:
        add_pending(mint, DEX, now - CONFIG.min_age_seconds)
    _trim_pending()


def _pending_path() -> str:
    return os.path.join(os.path.dirname(CONFIG.db_path) or ".", "pending.json")


def save_pending(now: float | None = None, force: bool = False) -> None:
    """Keep the waiting list on disk (the Railway volume) so a restart does not
    empty it. At most every PENDING_SAVE_EVERY_SECONDS; failures only log."""
    now = time.time() if now is None else now
    if not force and now - _save_state["last"] < PENDING_SAVE_EVERY_SECONDS:
        return
    _save_state["last"] = now
    path = _pending_path()
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({m: [v[0], v[1], PENDING_SOURCE.get(m, MIGRATION)] for m, v in PENDING.items()}, f)
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("could not save the waiting list: %s", exc)


def load_pending() -> int:
    """Restore the waiting list saved before a restart. Returns how many came back."""
    try:
        with open(_pending_path()) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return 0
    n = 0
    for mint, v in (data.items() if isinstance(data, dict) else []):
        try:
            first, last, source = float(v[0]), float(v[1]), str(v[2])
        except (TypeError, ValueError, IndexError):
            continue
        if mint not in PENDING:
            PENDING[mint] = [first, last]
            PENDING_SOURCE[mint] = source
            n += 1
    _trim_pending()
    return n


def due_migrations(now: float, max_items: int = DUE_PER_PASS) -> list[str]:
    """Pending mints old enough to look at again; drops those that waited too long.
    Never-checked mints go first, then the ones checked longest ago."""
    for mint, (first, _) in list(PENDING.items()):
        if now - first > _give_up_after(mint):
            del PENDING[mint]
            PENDING_SOURCE.pop(mint, None)
    due = [m for m, (first, last) in PENDING.items()
           if now - first >= CONFIG.min_age_seconds and now - last >= PENDING_RECHECK_SECONDS]
    due.sort(key=lambda m: (PENDING_SOURCE.get(m) != COPY_SOURCE, PENDING[m][1]))
    return due[:max_items]


async def drain_migrations(queue: asyncio.Queue) -> list[Candidate]:
    now = time.time()
    while not queue.empty():
        mint = queue.get_nowait().get("mint")
        if mint:
            add_pending(mint, MIGRATION, now)
    _trim_pending()
    due = due_migrations(now)
    for mint in due:
        PENDING[mint][1] = now
    by_source: dict[str, list[str]] = {}
    for mint in due:
        by_source.setdefault(PENDING_SOURCE.get(mint, MIGRATION), []).append(mint)
    found: list[Candidate] = []
    for source, mints in by_source.items():
        found += await enrich(mints, source)
    for c in found:  # in the window: hand over once, the cooldown takes it from here
        PENDING.pop(c.mint, None)
        PENDING_SOURCE.pop(c.mint, None)
    save_pending(now)
    return found
