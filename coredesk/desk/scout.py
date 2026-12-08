"""Discovery: PumpPortal migrations plus GeckoTerminal new and trending pools,
enriched by DexScreener. Only pairs inside the age and market-cap window come
out. Any enrichment error drops the batch instead of passing on partial
data."""
from __future__ import annotations

import asyncio
import logging
import time

from . import db
from .candidate import Candidate
from .config import CONFIG
from .sources import dexscreener, geckoterminal

logger = logging.getLogger("desk.scout")

# mint -> rank (1 = hottest) from the last GeckoTerminal trending pass. Read by RANK.
TRENDING_RANK: dict[str, int] = {}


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
        buys_h1=h1.get("buys"), sells_h1=h1.get("sells"), buys_h24=h24.get("buys"), sells_h24=h24.get("sells"),
        pool_address=pair.get("pairAddress"), dex=pair.get("dexId"), raw=pair,
    )


def in_window(c: Candidate) -> bool:
    age = c.age_seconds
    if age is None or not (CONFIG.min_age_seconds <= age <= CONFIG.max_age_seconds):
        return False
    mc = c.market_cap_usd
    return mc is not None and CONFIG.min_market_cap_usd <= mc <= CONFIG.max_market_cap_usd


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
        db.log_scan(cand.mint, cand.symbol, source, cand.age_seconds, cand.market_cap_usd,
                    cand.liquidity_usd, cand.to_snapshot())
        if in_window(cand):
            out.append(cand)
    return out


def _mints_from_pools(pools: list[dict]) -> list[str]:
    mints = []
    for p in pools:
        token_id = ((p.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id", "")
        if token_id.startswith("solana_"):
            mints.append(token_id.split("_", 1)[1])
    return list(dict.fromkeys(mints))


async def poll_once() -> list[Candidate]:
    try:
        new = await geckoterminal.new_pools()
    except Exception as exc:  # noqa: BLE001
        logger.warning("geckoterminal new_pools failed: %s", exc)
        new = []
    try:
        trending = await geckoterminal.trending_pools()
        TRENDING_RANK.clear()
        TRENDING_RANK.update({m: i + 1 for i, m in enumerate(_mints_from_pools(trending))})
    except Exception as exc:  # noqa: BLE001
        logger.warning("geckoterminal trending failed: %s", exc)
        trending = []
    mints = _mints_from_pools(new + trending)
    return await enrich(mints, "geckoterminal")


async def drain_migrations(queue: asyncio.Queue, max_items: int = 50) -> list[Candidate]:
    mints = []
    while not queue.empty() and len(mints) < max_items:
        mint = queue.get_nowait().get("mint")
        if mint:
            mints.append(mint)
    return await enrich(list(dict.fromkeys(mints)), "pumpportal_migration")
