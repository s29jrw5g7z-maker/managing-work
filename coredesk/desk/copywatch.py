"""Watches the wallets COPY follows and sees what they buy, live. Every 20
seconds it reads each wallet's newest transactions; a coin a followed wallet
just bought goes straight onto the waiting list, so the desk checks it within
seconds instead of waiting for it to show up in a trending list. It also
starts a copy-mirror buy (`copytrade.mirror`: fixed small stake, basic check
only, user's choice 2026-12-09), while the coin still goes through the guard
and the core rule as well. COPY's vote then knows the buy without asking the
RPC again. Sells are seen too: when a wallet sells a coin it bought and the desk
holds that coin because of it, risk sells as well ("same exit"). What each
wallet bought and sold is kept on the volume for the dashboard."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from . import copytrade, copywallets, db, rpc, scout
from .config import CONFIG
from .sources import dexscreener

logger = logging.getLogger("desk.copywatch")

WATCH_EVERY_SECONDS = 20
SIGS_PER_WALLET = 10
FRESH_BUY_SECONDS = 15 * 60     # older buys are history, not a signal
KEEP_BUYS = 20
TX_PER_POLL = 4                 # transaction reads per wallet per pass (RPC budget)
FLOODED_BELOW_PCT = 5           # under 5% own transactions in the last 30+ reads: copying can't see this wallet
COPY_MIN_SOL = 0.05             # smaller buys (top-ups, dust) are kept for the list but trigger nothing
RETELL_SECONDS = 15 * 60        # one log line per wallet and coin per 15 minutes
COPY = scout.COPY_SOURCE

# address -> {"seen": [signature, ...], "buys": [{"ts","mint","sol"}], "sells": [{"ts","mint"}]}
STATE: dict[str, dict] = {}
SYMBOLS: dict[str, str] = {}
_last = {"poll": 0.0, "save": 0.0}


_tasks: set = set()


def _spawn(coro) -> None:
    """Mirror buys run beside the watcher, so a 2-quote check never delays the next wallet."""
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:  # no loop (plain sync test): nothing to run
        coro.close()
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _path() -> str:
    return os.path.join(os.path.dirname(CONFIG.db_path) or ".", "copywatch.json")


def load() -> None:
    try:
        with open(_path()) as fh:
            data = json.load(fh)
        STATE.update(data.get("wallets") or {})
        SYMBOLS.update(data.get("symbols") or {})
    except (OSError, ValueError):
        pass


def save(force: bool = False) -> None:
    now = time.time()
    if not force and now - _last["save"] < 60:
        return
    _last["save"] = now
    tmp = _path() + ".tmp"
    try:
        with open(tmp, "w") as fh:
            json.dump({"wallets": STATE, "symbols": dict(list(SYMBOLS.items())[-500:])}, fh)
        os.replace(tmp, _path())
    except OSError as exc:
        logger.info("copywatch save failed: %s", type(exc).__name__)


def recent_buyers(mint: str, within: float = 3600, now: float | None = None) -> list[str]:
    """Followed wallets that bought `mint` in the last `within` seconds."""
    now = time.time() if now is None else now
    return [w for w, st in STATE.items()
            if any(b["mint"] == mint and now - b["ts"] <= within for b in st.get("buys", []))]


def copied_sellers(mint: str, entry_ts: float) -> list[str]:
    """Followed wallets that bought `mint` up to an hour before the desk did and
    sold it after the desk bought: the wallets this position copied, now out."""
    out = []
    for w, st in STATE.items():
        bought = any(b["mint"] == mint and entry_ts - 3600 <= b["ts"] <= entry_ts + 60 for b in st.get("buys", []))
        sold = any(s["mint"] == mint and s["ts"] >= entry_ts for s in st.get("sells", []))
        if bought and sold:
            out.append(w)
    return out


def summary(address: str, now: float | None = None) -> dict:
    """Last move (buy or sell) and today's counts, for the wallet list."""
    now = time.time() if now is None else now
    st = STATE.get(address, {})
    buys, sells = st.get("buys", []), st.get("sells", [])
    moves = [dict(b, side="buy") for b in buys] + [dict(s, side="sell") for s in sells]
    last = max(moves, key=lambda m: m["ts"]) if moves else None
    payers = st.get("payers", [])
    own_pct = round(100 * sum(payers) / len(payers)) if payers else None
    return {"own_pct": own_pct, "flooded": len(payers) >= 30 and own_pct is not None and own_pct < FLOODED_BELOW_PCT,
            "buys_today": sum(1 for b in buys if now - b["ts"] <= 86400),
            "sells_today": sum(1 for s in sells if now - s["ts"] <= 86400),
            "last": {"ts": last["ts"], "mint": last["mint"], "side": last["side"], "sol": last.get("sol"),
                     "symbol": SYMBOLS.get(last["mint"]) or ""} if last else None}


def _payer(tx: dict) -> str | None:
    keys = ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []
    if not keys:
        return None
    return keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]


async def _wallet_moves(address: str, now: float) -> tuple[list[dict], list[dict]]:
    """New buys and sells of one wallet. A signature counts as seen only once
    its transaction was read: a failed or empty read is tried again next pass,
    so a rate limit never loses a buy. At most TX_PER_POLL reads per wallet per
    pass (newest first), so a wallet flooded by other people's transactions
    cannot burn the RPC budget."""
    st = STATE.setdefault(address, {"seen": [], "buys": []})
    st.setdefault("sells", [])
    st.setdefault("payers", [])          # last 50 reads: 1 = the wallet signed it, 0 = someone else did
    sigs = await rpc.recent_signatures(address, SIGS_PER_WALLET)
    first_look = not st["seen"]
    seen = set(st["seen"])
    found, sold, reads = [], [], 0
    for s in sigs:
        sig = s["signature"]
        if sig in seen:
            continue
        ts = s.get("blockTime") or now
        if s.get("err") or now - ts > FRESH_BUY_SECONDS:
            seen.add(sig); st["seen"].insert(0, sig)  # failed or history: nothing to copy
            continue
        if reads >= TX_PER_POLL:
            break  # the rest next pass (if still fresh)
        reads += 1
        tx = await rpc.get_parsed_transaction(sig)
        if not tx:
            break  # not served yet: try again next pass
        seen.add(sig); st["seen"].insert(0, sig)
        st["payers"] = (st["payers"] + [1 if _payer(tx) == address else 0])[-50:]
        for mint, lamports in rpc.buys_in_tx(tx, address):
            buy = {"ts": ts, "mint": mint, "sol": round(lamports / 1e9, 4)}
            st["buys"] = (st["buys"] + [buy])[-KEEP_BUYS:]
            found.append(buy)
        for mint in rpc.sells_in_tx(tx, address):
            sell = {"ts": ts, "mint": mint}
            st["sells"] = (st["sells"] + [sell])[-KEEP_BUYS:]
            sold.append(sell)
    st["seen"] = st["seen"][:100]
    if first_look:
        logger.info("copywatch: watching %s…%s", address[:4], address[-4:])
    return found, sold


async def _symbols(mints: list[str]) -> None:
    unknown = [m for m in mints if m not in SYMBOLS]
    if not unknown:
        return
    try:
        pairs = await dexscreener.get_pairs_for_mints(unknown[:30])
    except Exception:  # noqa: BLE001  a name is nice to have
        return
    for p in pairs:
        base = p.get("baseToken") or {}
        if base.get("address") in unknown and base.get("symbol"):
            SYMBOLS[base["address"]] = str(base["symbol"])[:20]


async def poll_once(now: float | None = None) -> list[tuple[str, dict]]:
    now = time.time() if now is None else now
    if now - _last["poll"] < WATCH_EVERY_SECONDS:
        return []
    _last["poll"] = now
    names = {e["address"]: e["label"] for e in copywallets.entries()}
    hits: list[tuple[str, dict]] = []
    sells: list[tuple[str, dict]] = []
    for address in list(names)[:copywallets.MAX_WALLETS]:
        try:
            bought, sold = await _wallet_moves(address, now)
            hits += [(address, b) for b in bought]
            sells += [(address, s) for s in sold]
        except Exception as exc:  # noqa: BLE001  one wallet failing never stops the rest
            logger.info("copywatch %s…%s: %s %s", address[:4], address[-4:], type(exc).__name__, str(exc)[:120])
    if hits or sells:
        await _symbols([m["mint"] for _, m in hits + sells])
    hits = [(a, b) for a, b in hits if b["sol"] >= COPY_MIN_SOL]
    told = _last.setdefault("told", {})
    for address, buy in hits:
        key = f"{address}:{buy['mint']}"
        if now - told.get(key, 0.0) < RETELL_SECONDS:
            continue  # the same wallet adding to the same coin: already queued and logged
        told[key] = now
        scout.add_pending(buy["mint"], COPY, now - CONFIG.min_age_seconds)  # due at once
        who = names.get(address) or f"{address[:4]}…{address[-4:]}"
        sym = SYMBOLS.get(buy["mint"]) or buy["mint"][:6]
        db.log_event("copy", f"{who} kocht ${sym} ({buy['sol']:.2f} SOL): wordt nu gecheckt",
                     buy["mint"], SYMBOLS.get(buy["mint"]), {"wallet": address, "sol": buy["sol"]})
        logger.info("copywatch: %s bought %s for %.3f SOL", who, buy["mint"], buy["sol"])
        _spawn(copytrade.mirror(address, buy, who, SYMBOLS.get(buy["mint"]), now))
    for address, sell in sells:
        who = names.get(address) or f"{address[:4]}…{address[-4:]}"
        sym = SYMBOLS.get(sell["mint"]) or sell["mint"][:6]
        db.log_event("copy", f"{who} verkocht ${sym}", sell["mint"], SYMBOLS.get(sell["mint"]), {"wallet": address})
    for gone in [w for w in STATE if w not in names]:
        STATE.pop(gone, None)  # removed in the dashboard
    save(force=bool(hits or sells))
    return hits


async def watch_loop() -> None:
    from .loop import flatten_requested, paused
    load()
    while True:
        if not paused() and not flatten_requested():
            try:
                await poll_once()
            except Exception as exc:  # noqa: BLE001
                logger.warning("copywatch pass failed: %s", type(exc).__name__)
        await asyncio.sleep(5)
