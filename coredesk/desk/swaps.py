"""The latest swaps in a coin's pool, for WHALE and ALPHA, from GeckoTerminal's
free trades list (no key, no credits). Replaces Helius Parsed Events on
2026-12-11, after the Helius free plan ran out ("vervang helius gewoon").
The votes and their thresholds are unchanged; only the data source moved."""
from __future__ import annotations

from datetime import datetime

from .helius import MIN_SWAP_SOL, SOL_MINTS, Flow
from .infra import http
from .sources import geckoterminal

TRADES_TTL = 15.0  # two agents in one pass share one call; a recheck 90 s later asks again


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _ts(s) -> float | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def flow_from_trades(rows: list[dict], mint: str, limit: int = 100) -> Flow:
    """Per-wallet SOL flow from the newest `limit` trades of `mint` against SOL.
    Anomalous trades, other pairs (USDC) and dust are left out."""
    f = Flow()
    times = []
    for r in rows[: max(1, limit)]:
        a = (r or {}).get("attributes") or {}
        if a.get("is_anomalous"):
            continue
        wallet, src, dst = a.get("tx_from_address"), a.get("from_token_address"), a.get("to_token_address")
        if not wallet:
            continue
        if a.get("kind") == "buy" and src in SOL_MINTS and dst == mint:
            book, sol = f.buys, _f(a.get("from_token_amount"))
        elif a.get("kind") == "sell" and src == mint and dst in SOL_MINTS:
            book, sol = f.sells, _f(a.get("to_token_amount"))
        else:
            continue
        if sol < MIN_SWAP_SOL:
            continue
        f.swaps += 1
        book[wallet] = book.get(wallet, 0.0) + sol
        t = _ts(a.get("block_timestamp"))
        if t is not None:
            times.append(t)
    if len(times) > 1:
        f.span_s = max(times) - min(times)
    return f


async def pool_trades(pool: str) -> list[dict]:
    return await http.cached(f"gecko-trades:{pool}", TRADES_TTL, lambda: geckoterminal.trades(pool))
