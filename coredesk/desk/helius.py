"""Helius Parsed Events: the latest swaps in a coin's pool, for WHALE and
ALPHA. Read-only (POST /v1/parsed-events/transaction-history, 10 credits per
call, one call per coin that passed the guard). The API key comes from
HELIUS_API_KEY or from a Helius SOLANA_RPC_URL; it is never logged, and
error messages never contain the URL."""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import httpx

from .config import CONFIG
from .infra import http

BASE = "https://mainnet.helius-rpc.com/v1/parsed-events/transaction-history"
WSOL = "So11111111111111111111111111111111111111112"
SOL_MINTS = {WSOL, "11111111111111111111111111111111"}  # a summary may name native SOL by the system program
LAMPORTS = 1_000_000_000
MIN_SWAP_SOL = 0.001  # below this it is dust or rent, not a trade


class HeliusError(RuntimeError):
    """A Parsed Events failure. The message never contains the URL or key."""


def api_key() -> str | None:
    key = os.getenv("HELIUS_API_KEY")
    if key:
        return key.strip()
    u = urlparse(CONFIG.solana_rpc_url)
    if (u.hostname or "").endswith("helius-rpc.com"):
        vals = parse_qs(u.query).get("api-key")
        if vals and vals[0]:
            return vals[0]
    return None


@dataclass
class Flow:
    """Per-wallet SOL flow in one pool, from the sampled swaps."""
    swaps: int = 0                      # swaps against this coin in the sample
    span_s: float = 0.0                 # seconds between oldest and newest sampled swap
    buys: dict[str, float] = field(default_factory=dict)   # wallet -> SOL spent on the coin
    sells: dict[str, float] = field(default_factory=dict)  # wallet -> SOL received for the coin


def _side(tx: dict, mint: str) -> tuple[str, str, float] | None:
    """('buy'|'sell', wallet, SOL) for one swap of `mint` against SOL, else None.
    Uses the swap summary when Helius has one, else the token transfers."""
    payer = tx.get("feePayer")
    if not payer:
        return None
    pd = ((tx.get("summary") or {}).get("parsedData") or {})
    if pd.get("type") == "swap":
        i, o = pd.get("input_mint"), pd.get("output_mint")
        try:
            if i in SOL_MINTS and o == mint:
                return "buy", payer, int(pd["in_amount"]) / LAMPORTS
            if i == mint and o in SOL_MINTS:
                return "sell", payer, int(pd["actual_out_amount"]) / LAMPORTS
        except (KeyError, TypeError, ValueError):
            pass
    got = sent = 0
    sol_out = sol_in = 0.0
    for t in tx.get("tokenTransfers") or []:
        amt = t.get("rawTokenAmount") or 0
        if t.get("mint") == mint:
            if t.get("toUserAccount") == payer:
                got += amt
            if t.get("fromUserAccount") == payer:
                sent += amt
        elif t.get("mint") == WSOL:
            if t.get("fromUserAccount") == payer:
                sol_out += amt / LAMPORTS
            if t.get("toUserAccount") == payer:
                sol_in += amt / LAMPORTS
    if (got and not sent and sol_out <= 0) or (sent and not got and sol_in <= 0):
        # Paid or paid out in native SOL (PumpSwap, many bots): no wSOL transfer.
        n_out, n_in = _native(tx, payer)
        sol_out = sol_out or n_out
        sol_in = sol_in or n_in
    if got and not sent and sol_out >= MIN_SWAP_SOL:
        return "buy", payer, sol_out
    if sent and not got and sol_in >= MIN_SWAP_SOL:
        return "sell", payer, sol_in
    return None  # arbitrage, liquidity, non-SOL pair or unparsed: not counted


def _native(tx: dict, payer: str) -> tuple[float, float]:
    """(SOL out, SOL in) for the payer in native SOL: from nativeTransfers, else
    from the payer's balance change (which includes the fee, so it is a ceiling)."""
    out = sum((t.get("amount") or 0) for t in tx.get("nativeTransfers") or []
              if t.get("fromUserAccount") == payer and t.get("toUserAccount") != payer) / LAMPORTS
    into = sum((t.get("amount") or 0) for t in tx.get("nativeTransfers") or []
               if t.get("toUserAccount") == payer and t.get("fromUserAccount") != payer) / LAMPORTS
    if out or into:
        return out, into
    for a in tx.get("accountData") or []:
        if a.get("account") == payer:
            change = (a.get("nativeBalanceChange") or 0) / LAMPORTS
            return (-change, 0.0) if change < 0 else (0.0, change)
    return 0.0, 0.0


def flow_from(results: list[dict], mint: str) -> Flow:
    f = Flow()
    times = []
    for r in results:
        if r.get("parserStatus") != "OK":
            continue
        tx = r.get("parsed") or {}
        if tx.get("transactionStatus") not in (None, "OK"):
            continue
        side = _side(tx, mint)
        if not side:
            continue
        kind, wallet, sol = side
        f.swaps += 1
        if tx.get("blockTime"):
            times.append(tx["blockTime"])
        book = f.buys if kind == "buy" else f.sells
        book[wallet] = book.get(wallet, 0.0) + sol
    if len(times) > 1:
        f.span_s = max(times) - min(times)
    return f


HISTORY_TTL = 15.0       # a recheck 90 s later asks again; two agents in one pass share one call
RETRY_STATUS = {429, 500, 502, 503, 504}


async def pool_history(pool: str, limit: int = 100) -> list[dict]:
    """The newest swaps of `pool`, cached HISTORY_TTL seconds. A 429/5xx or a dropped
    connection is asked once more after a short wait (2026-12-09 audit)."""
    return await http.cached(f"helius:{pool}:{limit}", HISTORY_TTL, lambda: _pool_history(pool, limit))


async def _pool_history(pool: str, limit: int) -> list[dict]:
    key = api_key()
    if not key:
        raise HeliusError("geen Helius-key")
    resp = None
    for wait in (1.0, None):
        try:
            async with http.session() as client:
                resp = await client.post(BASE, params={"api-key": key}, timeout=20,
                                         json={"address": pool, "limit": max(1, min(limit, 100)),
                                               "sortOrder": "desc", "commitment": "confirmed",
                                               "status": "succeeded"})
        except httpx.HTTPError as exc:
            if wait is None:
                raise HeliusError(f"Helius parsed-events: {type(exc).__name__}") from None
            await asyncio.sleep(wait)
            continue
        if resp.status_code in RETRY_STATUS and wait is not None:
            await asyncio.sleep(wait)
            continue
        break
    if resp.status_code != 200:
        raise HeliusError(f"Helius parsed-events: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError:
        raise HeliusError("Helius parsed-events: geen JSON") from None
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise HeliusError("Helius parsed-events: onverwacht antwoord")
    return rows
