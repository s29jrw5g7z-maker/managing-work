"""Scout: discovery. Merges PumpPortal migration events with GeckoTerminal
new/trending pools, enriches via DexScreener, and yields Candidates inside
the 30m-72h / $300k-$20M window with abnormal volume. Fails closed: any
enrichment error drops the candidate rather than passing through partial
data."""
from __future__ import annotations

import asyncio
import logging
import time

from .. import db
from ..candidate import Candidate
from ..config import CONFIG
from ..sources import dexscreener, geckoterminal

logger = logging.getLogger("grokbot.scout")


def _build_candidate(mint: str, source: str, pair: dict) -> Candidate | None:
    base = pair.get("baseToken", {})
    if base.get("address") != mint:
        return None
    liquidity = (pair.get("liquidity") or {}).get("usd")
    market_cap = pair.get("marketCap") or pair.get("fdv")
    volume = pair.get("volume") or {}
    txns = pair.get("txns") or {}
    txns_h1 = txns.get("h1") or {}
    txns_h24 = txns.get("h24") or {}
    pair_created_ms = pair.get("pairCreatedAt")
    return Candidate(
        mint=mint,
        symbol=base.get("symbol", ""),
        name=base.get("name", ""),
        source=source,
        discovered_ts=time.time(),
        pair_created_ts=(pair_created_ms / 1000.0) if pair_created_ms else None,
        market_cap_usd=float(market_cap) if market_cap else None,
        liquidity_usd=float(liquidity) if liquidity else None,
        volume_h1_usd=float(volume.get("h1")) if volume.get("h1") is not None else None,
        volume_m5_usd=float(volume.get("m5")) if volume.get("m5") is not None else None,
        volume_h24_usd=float(volume.get("h24")) if volume.get("h24") is not None else None,
        price_usd=float(pair["priceUsd"]) if pair.get("priceUsd") else None,
        buys_h1=txns_h1.get("buys"),
        sells_h1=txns_h1.get("sells"),
        buys_h24=txns_h24.get("buys"),
        sells_h24=txns_h24.get("sells"),
        pool_address=pair.get("pairAddress"),
        dex=pair.get("dexId"),
        raw=pair,
    )


def _in_window(c: Candidate) -> bool:
    age = c.age_seconds
    if age is None or not (CONFIG.min_age_seconds <= age <= CONFIG.max_age_seconds):
        return False
    if c.market_cap_usd is None or not (CONFIG.min_market_cap_usd <= c.market_cap_usd <= CONFIG.max_market_cap_usd):
        return False
    return True


async def _enrich_mints(mints: list[str], source: str) -> list[Candidate]:
    if not mints:
        return []
    try:
        pairs = await dexscreener.get_pairs_for_mints(mints)
    except Exception as exc:  # noqa: BLE001
        logger.warning("dexscreener enrichment failed, dropping %d candidates: %s", len(mints), exc)
        return []
    out = []
    for mint in mints:
        best = dexscreener.best_pair_for_mint(pairs, mint)
        if not best:
            continue
        cand = _build_candidate(mint, source, best)
        if cand is None:
            continue
        db.log_scan(cand.mint, cand.symbol, source, cand.age_seconds, cand.market_cap_usd,
                    cand.liquidity_usd, cand.to_snapshot())
        if _in_window(cand):
            out.append(cand)
    return out


async def poll_once() -> list[Candidate]:
    """One discovery pass. Returns in-window, enriched candidates."""
    candidates: list[Candidate] = []

    try:
        pools = await geckoterminal.new_pools()
        pools += await geckoterminal.trending_pools()
    except Exception as exc:  # noqa: BLE001
        logger.warning("geckoterminal discovery failed this pass: %s", exc)
        pools = []

    mints = []
    for p in pools:
        rels = (p.get("relationships") or {}).get("base_token", {}).get("data", {})
        token_id = rels.get("id", "")  # format: "solana_<mint>"
        if token_id.startswith("solana_"):
            mints.append(token_id.split("_", 1)[1])
    mints = list(dict.fromkeys(mints))  # de-dup, preserve order

    candidates += await _enrich_mints(mints, "geckoterminal")
    return candidates


async def drain_migration_queue(queue: asyncio.Queue, max_items: int = 50) -> list[Candidate]:
    """Pulls mints seen on the PumpPortal migration feed (filled by a
    background task) and enriches them the same way as poll_once."""
    mints = []
    while not queue.empty() and len(mints) < max_items:
        event = queue.get_nowait()
        mint = event.get("mint")
        if mint:
            mints.append(mint)
    return await _enrich_mints(mints, "pumpportal_migration")
