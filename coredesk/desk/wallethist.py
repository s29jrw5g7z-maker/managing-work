"""Every transaction of the burner wallet, read from the chain, for the
dashboard (user, 2026-12-09: "volledige following van me burner Wallet, laat
saldo ook kloppen"). The desk's own bookkeeping misses the sniper's trades,
fees, Jito tips and rent refunds; this list is what Phantom shows.

Read-only: one getSignaturesForAddress every POLL_SECONDS and at most
READS_PER_POLL getTransaction calls for new signatures. Only the wallet's own
SOL change per transaction and the coin it moved are kept."""
from __future__ import annotations

import asyncio
import logging
import time

from . import db, rpc, wallet, walletbal

logger = logging.getLogger("desk.wallethist")
POLL_SECONDS = 60
READS_PER_POLL = 8
KEEP = 40
RENT_REFUND_MAX = 0.0025    # closing a token account gives back ~0.002 SOL

_state: dict = {"txs": [], "seen": set(), "error": None, "ts": None}


def classify(tx: dict, owner: str) -> dict | None:
    """{'sol': change in SOL, 'kind', 'mint'} for one parsed transaction."""
    if not tx or not tx.get("meta"):
        return None
    meta = tx["meta"]
    keys = tx["transaction"]["message"]["accountKeys"]
    idx = next((i for i, k in enumerate(keys) if (k.get("pubkey") if isinstance(k, dict) else k) == owner), None)
    if idx is None:
        return None
    sol = (meta["postBalances"][idx] - meta["preBalances"][idx]) / 1e9

    def held(rows):
        out = {}
        for b in rows or []:
            if b.get("owner") == owner and b.get("mint") != "So11111111111111111111111111111111111111112":
                out[b["mint"]] = out.get(b["mint"], 0) + int((b.get("uiTokenAmount") or {}).get("amount") or 0)
        return out
    pre, post = held(meta.get("preTokenBalances")), held(meta.get("postTokenBalances"))
    moved = {m: post.get(m, 0) - pre.get(m, 0) for m in set(pre) | set(post)}
    moved = {m: d for m, d in moved.items() if d}
    mint = max(moved, key=lambda m: abs(moved[m])) if moved else None
    if meta.get("err"):
        kind = "failed"
    elif mint and moved[mint] > 0 and sol < 0:
        kind = "buy"
    elif mint and moved[mint] < 0 and sol > 0:
        kind = "sell"
    elif 0 < sol <= RENT_REFUND_MAX and not mint:
        kind = "refund"
    elif sol > 0:
        kind = "in"
    elif sol < 0:
        kind = "out"
    else:
        kind = "other"
    return {"sol": sol, "kind": kind, "mint": mint}


def _symbol(mint: str | None) -> str | None:
    if not mint:
        return None
    with db.connect() as conn:
        row = conn.execute("SELECT symbol FROM positions WHERE mint=? UNION ALL "
                           "SELECT symbol FROM exits WHERE mint=? LIMIT 1", (mint, mint)).fetchone()
    return row[0] if row and row[0] else None


async def refresh() -> None:
    try:
        owner = wallet.public_key()
        sigs = await rpc.recent_signatures(owner, KEEP)
    except Exception as exc:  # noqa: BLE001
        _state["error"] = type(exc).__name__
        return
    known = {t["sig"] for t in _state["txs"]}
    reads, failed = 0, None
    for s in sigs:
        sig = s.get("signature")
        if not sig or sig in known or sig in _state["seen"]:
            continue
        if reads >= READS_PER_POLL:
            break
        reads += 1
        try:
            info = classify(await rpc.get_parsed_transaction(sig), owner)
        except Exception as exc:  # noqa: BLE001
            failed = type(exc).__name__
            break          # try this one again next poll
        _state["seen"].add(sig)
        if info is None:
            continue
        info.update(sig=sig, ts=s.get("blockTime") or time.time(), symbol=_symbol(info["mint"]))
        _state["txs"].append(info)
    _state["txs"] = sorted(_state["txs"], key=lambda t: -t["ts"])[:KEEP]
    _state["ts"], _state["error"] = time.time(), failed


async def hist_loop() -> None:
    if not walletbal.enabled():
        return
    while True:
        await refresh()
        await asyncio.sleep(POLL_SECONDS)


TRADE_KINDS = ("buy", "sell", "refund", "failed")


def view() -> dict:
    if not walletbal.enabled():
        return {"enabled": False, "txs": []}
    day = time.time() - 86400
    last24 = [t for t in _state["txs"] if t["ts"] >= day]
    return {"enabled": True, "error": _state["error"], "ts": _state["ts"],
            "net_24h": round(sum(t["sol"] for t in last24), 6), "n_24h": len(last24),
            # trading only: buys, sells, rent refunds and failed-tx fees; deposits/withdrawals left out
            "trades_24h": round(sum(t["sol"] for t in last24 if t["kind"] in TRADE_KINDS), 6),
            "txs": [{"ts": t["ts"], "kind": t["kind"], "sol": round(t["sol"], 6),
                     "symbol": t["symbol"], "mint": t["mint"], "sig": t["sig"]} for t in _state["txs"][:25]]}
