"""Pump.fun fast-climb sniper: watches fresh launches on the bonding curve,
buys the ones that climb fast and clean, and exits with four fixed rules.

Real orders only (no paper mode): it starts only when LIVE_TRADING=true and a
burner key is set. Signing happens in wallet.py, nowhere else. Layouts and
discriminators were checked against the official pump IDL; the prompt's
fee_recipient offset 40:72 was wrong, the Global account has a bool before
the authority, so the recipient sits at bytes 41:73.

Shared safety: the desk's kill switches (pause, max open positions, max buys
per hour, daily loss limit) gate every buy, the FLATTEN flag sells every
sniper position, and positions live in the desk's positions table with
mode='pump' (prices in SOL per raw token), which the normal Jupiter risk
loop skips."""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import random
import sqlite3
import struct
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx
import websockets
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction

from . import alerts, db, rpc
from .config import CONFIG

logger = logging.getLogger("desk.fastclimb")

# ---------------------------------------------------------------- constants
PUMP = Pubkey.from_string("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P")
FEE_PROGRAM = Pubkey.from_string("pfeeUxB6jkeY1Hxd7CsFCAjcbHA9rWtchMGdZ6VojVZ")
TOKEN_LEGACY = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
TOKEN_2022 = Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
SYSTEM = Pubkey.from_string("11111111111111111111111111111111")
FALLBACK_FEE_RECIPIENT = Pubkey.from_string("CebN5WGQ4jvEPvsVU4EoHEpgzq1VV7AbicfhtW4xC9iM")
JITO_TIP_FALLBACK = [
    "96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5", "HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe",
    "Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY", "ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49",
    "DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh", "ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt",
    "DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL", "3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT",
]

CREATE_EVENT = bytes.fromhex("1b72a94ddeeb6376")
TRADE_EVENT = bytes.fromhex("bddb7fd34ee661ee")
GLOBAL_ACCOUNT = bytes.fromhex("a7e8e8b1c86c727f")
STREAM_IDLE_SECONDS = 60.0   # no pump.fun log for this long = stalled stream, reconnect
BUY_EXACT_SOL_IN = bytes.fromhex("38fc74089edfcd5f")
BUY = bytes.fromhex("66063d1201daebea")
SELL = bytes.fromhex("33e685a4017f83ad")
LAMPORTS = 1_000_000_000
CU_LIMIT = 220_000
FEE_GUESS = 0.02  # protocol + creator fee, deliberately high so min amounts stay safe


def _pda(seeds: list[bytes], program: Pubkey) -> Pubkey:
    return Pubkey.find_program_address(seeds, program)[0]


GLOBAL = _pda([b"global"], PUMP)
EVENT_AUTHORITY = _pda([b"__event_authority"], PUMP)
GLOBAL_VOLUME = _pda([b"global_volume_accumulator"], PUMP)
FEE_CONFIG = _pda([b"fee_config", bytes(PUMP)], FEE_PROGRAM)


def bonding_curve_pda(mint: Pubkey) -> Pubkey:
    return _pda([b"bonding-curve", bytes(mint)], PUMP)


def bonding_curve_v2_pda(mint: Pubkey) -> Pubkey:
    return _pda([b"bonding-curve-v2", bytes(mint)], PUMP)


def creator_vault_pda(creator: Pubkey) -> Pubkey:
    return _pda([b"creator-vault", bytes(creator)], PUMP)


def user_volume_pda(user: Pubkey) -> Pubkey:
    return _pda([b"user_volume_accumulator", bytes(user)], PUMP)


def ata(owner: Pubkey, mint: Pubkey, token_program: Pubkey) -> Pubkey:
    return _pda([bytes(owner), bytes(token_program), bytes(mint)], ATA_PROGRAM)


# ------------------------------------------------------------ event decoding
class _R:
    def __init__(self, data: bytes, pos: int = 0):
        self.d, self.p = data, pos

    def left(self) -> int:
        return len(self.d) - self.p

    def take(self, n: int) -> bytes:
        if self.left() < n:
            raise ValueError("short")
        b = self.d[self.p:self.p + n]
        self.p += n
        return b

    def u64(self) -> int:
        return struct.unpack("<Q", self.take(8))[0]

    def i64(self) -> int:
        return struct.unpack("<q", self.take(8))[0]

    def u8(self) -> int:
        return self.take(1)[0]

    def pub(self) -> Pubkey:
        return Pubkey.from_bytes(self.take(32))

    def string(self) -> str:
        n = struct.unpack("<I", self.take(4))[0]
        if n > 512:
            raise ValueError("string too long")
        return self.take(n).decode("utf-8", "replace")


def decode_event(b64: str, create_v2_hint: bool = False) -> dict | None:
    """One 'Program data:' payload -> dict, or None for anything we do not trade on."""
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:  # noqa: BLE001
        return None
    if len(raw) < 8:
        return None
    disc, r = raw[:8], _R(raw, 8)
    try:
        if disc == TRADE_EVENT:
            ev = {"type": "trade", "mint": r.pub(), "sol": r.u64(), "tokens": r.u64(), "is_buy": bool(r.u8()),
                  "user": r.pub(), "ts": r.i64(), "vsol": r.u64(), "vtoken": r.u64(), "rsol": r.u64(),
                  "rtoken": r.u64()}
            return ev
        if disc == CREATE_EVENT:
            ev = {"type": "create", "name": r.string(), "symbol": r.string(), "uri": r.string(), "mint": r.pub(),
                  "curve": r.pub(), "user": r.pub(), "creator": r.pub(), "ts": r.i64(), "vtoken": r.u64(),
                  "vsol": r.u64(), "rtoken": r.u64(), "supply": r.u64(),
                  "token_program": TOKEN_2022 if create_v2_hint else TOKEN_LEGACY, "mayhem": False,
                  "cashback": False}
            if r.left() >= 32:
                ev["token_program"] = r.pub()
            if r.left() >= 1:
                ev["mayhem"] = bool(r.u8())
            if r.left() >= 1:
                ev["cashback"] = bool(r.u8())
            return ev
    except (ValueError, struct.error):
        return None
    return None


def loss_streak_pause(now: float | None = None) -> str | None:
    """After FC_LOSS_STREAK losing snipes in a row the sniper waits
    FC_LOSS_PAUSE_SECONDS from the last of them. Read from the exits table, so
    a restart does not reset it."""
    n, wait = CONFIG.fc_loss_streak, CONFIG.fc_loss_pause_seconds
    if n <= 0 or wait <= 0:
        return None
    now = time.time() if now is None else now
    with db.connect() as conn:
        rows = conn.execute("SELECT ts, pnl_pct FROM exits WHERE source='sniper' OR (source IS NULL AND mode='pump') "
                            "ORDER BY ts DESC LIMIT ?", (n,)).fetchall()
    if len(rows) < n or any((r[1] or 0) >= 0 for r in rows):
        return None
    until = rows[0][0] + wait
    if now >= until:
        return None
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        hhmm = datetime.fromtimestamp(until, ZoneInfo("Europe/Amsterdam")).strftime("%H:%M")
    except Exception:  # noqa: BLE001  no tz data in the image: show UTC instead of failing the check
        hhmm = time.strftime("%H:%M UTC", time.gmtime(until))
    return f"{n} verliezers op rij: sniper wacht tot {hhmm}"


def _amsterdam_midnight(now: float) -> tuple[float, float]:
    """Start of today and of tomorrow, Amsterdam time (UTC when the image has no tz data)."""
    from datetime import datetime, timedelta
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Amsterdam")
    except Exception:  # noqa: BLE001
        from datetime import timezone
        tz = timezone.utc
    start = datetime.fromtimestamp(now, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def profit_lock(now: float | None = None) -> str | None:
    """The sniper keeps today's profit: once its running result since midnight (Amsterdam)
    reached FC_PROFIT_LOCK_SOL and then fell back by FC_PROFIT_GIVEBACK_PCT of that peak,
    it stops buying until midnight. Read from the exits table, so a restart does not reset it."""
    floor_sol, giveback = CONFIG.fc_profit_lock_sol, CONFIG.fc_profit_giveback_pct
    if floor_sol <= 0 or giveback <= 0:
        return None
    now = time.time() if now is None else now
    start, _ = _amsterdam_midnight(now)
    with db.connect() as conn:
        rows = conn.execute("SELECT net_pnl_sol, gross_pnl_sol FROM exits WHERE ts >= ? AND ts <= ? AND "
                            "(source='sniper' OR (source IS NULL AND mode='pump')) ORDER BY ts",
                            (start, now)).fetchall()
    run = peak = 0.0
    locked = False
    for net, gross in rows:
        run += net if net is not None else (gross or 0.0)
        peak = max(peak, run)
        if peak >= floor_sol and run <= peak * (1 - giveback / 100.0):
            locked = True
    if not locked:
        return None
    return f"winst vastgezet (top +{peak:.3f} SOL vandaag, nu {run:+.3f}): sniper stopt tot middernacht"


def curve_state(raw: bytes) -> tuple[Pubkey, bool]:
    """BondingCurve account -> (creator, is_mayhem_mode). The program derives the creator vault
    from this creator, which can differ from the CreateEvent's creator (2026-12-09: a buy with the
    event's creator failed with ConstraintSeeds 2006 on creator_vault)."""
    if len(raw) < 81:
        raise ValueError("bonding curve account too short")
    return Pubkey.from_bytes(raw[49:81]), len(raw) > 81 and raw[81] == 1


def parse_logs(logs: list[str]) -> list[dict]:
    v2 = any("Instruction: CreateV2" in ln for ln in logs)
    out = []
    for ln in logs:
        if ln.startswith("Program data: "):
            ev = decode_event(ln[14:].strip(), v2)
            if ev:
                out.append(ev)
    return out


# ------------------------------------------------------------------ momentum
@dataclass
class Launch:
    mint: str
    curve: str
    creator: str
    symbol: str
    token_program: Pubkey
    supply: int
    create_slot: int
    created_at: float
    buyers: set = field(default_factory=set)
    slot0_buyers: set = field(default_factory=set)
    buy_sol: float = 0.0
    sell_sol: float = 0.0
    buys: deque = field(default_factory=deque)  # (t, sol)
    creator_tokens: int = 0
    rsol: int = 0
    vsol: int = 0
    vtoken: int = 0
    last_buy_t: float = 0.0
    state: str = "watching"  # watching | rejected | triggered
    reason: str = ""
    done_at: float = 0.0
    mayhem: bool = False


REJECT_KEYS = ["slot0_bundle", "dev_allocation", "dev_dump", "low_buyers", "low_velocity", "out_of_sol_range",
               "low_ratio", "unsupported_mode"]


class MomentumEngine:
    """Holds launches for at most fc_hold_seconds and says yes or no. Pure
    logic: no network, time is passed in, so it can be tested exactly."""

    def __init__(self) -> None:
        self.active: dict[str, Launch] = {}
        self.launches_seen = 0
        self.passed = 0
        self.passed_volume = 0  # passed with 6-7 buyers on high volume
        self.rejections: dict[str, int] = {k: 0 for k in REJECT_KEYS}

    def _reject(self, ln: Launch, reason: str, now: float) -> tuple[str, Launch, str]:
        ln.state, ln.reason, ln.done_at = "rejected", reason, now
        self.rejections[reason] = self.rejections.get(reason, 0) + 1
        return ("reject", ln, reason)

    def on_create(self, ev: dict, slot: int, now: float) -> tuple[str, Launch, str] | None:
        self.launches_seen += 1
        ln = Launch(mint=str(ev["mint"]), curve=str(ev["curve"]), creator=str(ev["creator"]),
                    symbol=(ev["symbol"] or "?")[:12], token_program=ev["token_program"], supply=ev["supply"],
                    create_slot=slot, created_at=now, vsol=ev["vsol"], vtoken=ev["vtoken"], last_buy_t=now)
        self.active[ln.mint] = ln
        ln.mayhem = bool(ev.get("mayhem"))
        # Mayhem launches (about half of all launches on 2026-12-09) trade like any other once the
        # buy and sell name Global's mayhem fee recipient; verified by simulating a buy and a sell on
        # mainnet. Cashback launches use a layout we have not verified: still rejected (fail closed).
        if ev.get("cashback") or (ln.mayhem and not CONFIG.fc_mayhem):
            return self._reject(ln, "unsupported_mode", now)
        return None

    def check(self, ln: Launch, now: float) -> tuple[bool, str]:
        age = max(now - ln.created_at, 1e-6)
        n = len(ln.buyers)
        if n < CONFIG.fc_min_buyers:
            # Fewer buyers only on real volume: the buyers' own SOL, not the curve's start value.
            if not (n >= CONFIG.fc_volume_min_buyers and ln.buy_sol >= CONFIG.fc_volume_sol):
                return False, "low_buyers"
        sol = ln.rsol / LAMPORTS
        if not (CONFIG.fc_min_sol <= sol <= CONFIG.fc_max_sol):
            return False, "out_of_sol_range"
        if ln.buy_sol / max(ln.sell_sol, 1e-9) < CONFIG.fc_min_ratio:
            return False, "low_ratio"
        last3 = sum(s for t, s in ln.buys if now - t <= 3.0) / 3.0
        avg = ln.buy_sol / age
        if not last3 > avg:
            return False, "low_velocity"
        return True, ""

    def on_trade(self, ev: dict, slot: int, now: float) -> tuple[str, Launch, str] | None:
        ln = self.active.get(str(ev["mint"]))
        if ln is None or ln.state != "watching":
            return None
        ln.rsol, ln.vsol, ln.vtoken = ev["rsol"], ev["vsol"], ev["vtoken"]
        user, sol = str(ev["user"]), ev["sol"] / LAMPORTS
        if ev["is_buy"]:
            if user == ln.creator:
                ln.creator_tokens += ev["tokens"]
                if ln.supply and ln.creator_tokens / ln.supply > 0.04:
                    return self._reject(ln, "dev_allocation", now)
            else:
                ln.buyers.add(user)
                if slot == ln.create_slot:
                    ln.slot0_buyers.add(user)
                    if len(ln.slot0_buyers) > 2:
                        return self._reject(ln, "slot0_bundle", now)
            ln.buy_sol += sol
            ln.buys.append((now, sol))
            ln.last_buy_t = now
        else:
            if user == ln.creator:
                return self._reject(ln, "dev_dump", now)
            ln.sell_sol += sol
        age = now - ln.created_at
        if CONFIG.fc_min_age_seconds <= age <= CONFIG.fc_hold_seconds:
            ok, _ = self.check(ln, now)
            if ok:
                ln.state, ln.done_at = "triggered", now
                self.passed += 1
                if len(ln.buyers) < CONFIG.fc_min_buyers:
                    self.passed_volume += 1
                    return ("trigger", ln, "volume")
                return ("trigger", ln, "")
        return None

    def sweep(self, now: float) -> list[tuple[str, Launch, str]]:
        """Launches that ran out of time are rejected with the condition that failed;
        finished ones are forgotten after a short while."""
        out = []
        for mint, ln in list(self.active.items()):
            if ln.state == "watching" and now - ln.created_at > CONFIG.fc_hold_seconds:
                _, why = self.check(ln, now)
                out.append(self._reject(ln, why or "low_velocity", now))
            elif ln.state != "watching" and now - ln.done_at > 30:
                del self.active[mint]
        return out


# --------------------------------------------------------------- tx building
def curve_tokens_out(vsol: int, vtoken: int, sol_in: int) -> int:
    net = int(sol_in * (1 - FEE_GUESS))
    return max(0, vtoken - (vsol * vtoken) // (vsol + net)) if vsol + net > 0 else 0


def curve_sol_out(vsol: int, vtoken: int, tokens: int) -> int:
    return int((tokens * vsol) // (vtoken + tokens) * (1 - FEE_GUESS)) if vtoken + tokens > 0 else 0


def _metas(spec: list[tuple[Pubkey, bool, bool]]) -> list[AccountMeta]:
    return [AccountMeta(k, s, w) for k, s, w in spec]  # (key, signer, writable)


def _remaining(mint: Pubkey, buyback: list[Pubkey]) -> list[AccountMeta]:
    """Since the buyback upgrade every curve trade needs bonding_curve_v2 first, then all 8
    Global.buyback_fee_recipients (the program checks both; found and verified by simulation)."""
    return [AccountMeta(bonding_curve_v2_pda(mint), False, False)] + [AccountMeta(k, False, True) for k in buyback]


def buy_instruction(user: Pubkey, mint: Pubkey, creator: Pubkey, token_program: Pubkey, fee_recipient: Pubkey,
                    spend_lamports: int, min_tokens_out: int, track_volume: int = 0,
                    buyback: list[Pubkey] | None = None) -> Instruction:
    curve = bonding_curve_pda(mint)
    accounts = _metas([
        (GLOBAL, False, False), (fee_recipient, False, True), (mint, False, False), (curve, False, True),
        (ata(curve, mint, token_program), False, True), (ata(user, mint, token_program), False, True),
        (user, True, True), (SYSTEM, False, False), (token_program, False, False),
        (creator_vault_pda(creator), False, True), (EVENT_AUTHORITY, False, False), (PUMP, False, False),
        (GLOBAL_VOLUME, False, False), (user_volume_pda(user), False, True), (FEE_CONFIG, False, False),
        (FEE_PROGRAM, False, False)])
    return Instruction(PUMP, BUY_EXACT_SOL_IN + struct.pack("<QQB", spend_lamports, min_tokens_out, track_volume),
                       accounts + _remaining(mint, buyback or []))


def sell_instruction(user: Pubkey, mint: Pubkey, creator: Pubkey, token_program: Pubkey, fee_recipient: Pubkey,
                     token_amount: int, min_sol_out: int, buyback: list[Pubkey] | None = None) -> Instruction:
    curve = bonding_curve_pda(mint)
    accounts = _metas([
        (GLOBAL, False, False), (fee_recipient, False, True), (mint, False, False), (curve, False, True),
        (ata(curve, mint, token_program), False, True), (ata(user, mint, token_program), False, True),
        (user, True, True), (SYSTEM, False, False), (creator_vault_pda(creator), False, True),
        (token_program, False, False), (EVENT_AUTHORITY, False, False), (PUMP, False, False),
        (FEE_CONFIG, False, False), (FEE_PROGRAM, False, False)])
    return Instruction(PUMP, SELL + struct.pack("<QQ", token_amount, min_sol_out),
                       accounts + _remaining(mint, buyback or []))


def create_ata_instruction(payer: Pubkey, owner: Pubkey, mint: Pubkey, token_program: Pubkey) -> Instruction:
    return Instruction(ATA_PROGRAM, bytes([1]), _metas([
        (payer, True, True), (ata(owner, mint, token_program), False, True), (owner, False, False),
        (mint, False, False), (SYSTEM, False, False), (token_program, False, False)]))


def build_unsigned(payer: Pubkey, instructions: list[Instruction], blockhash: Hash, priority_micro: int,
                   tip_to: Pubkey | None, tip_lamports: int) -> bytes:
    ixs = [set_compute_unit_limit(CU_LIMIT), set_compute_unit_price(priority_micro)] + instructions
    if tip_to is not None and tip_lamports > 0:
        ixs.append(transfer(TransferParams(from_pubkey=payer, to_pubkey=tip_to, lamports=tip_lamports)))
    msg = MessageV0.try_compile(payer, ixs, [], blockhash)
    return bytes(VersionedTransaction.populate(msg, [Signature.default()]))


# ------------------------------------------------------------------ executor
class LiveExecutor:
    """Blockhash refresher, builder and parallel sender (RPC and Jito). Errors
    never contain the RPC URL."""

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(timeout=10)
        self.blockhash: Hash | None = None
        self.fee_recipient: Pubkey = FALLBACK_FEE_RECIPIENT
        self.mayhem_fee_recipient: Pubkey | None = None   # Global bytes 483:515, required on mayhem coins
        self.tip_accounts: list[Pubkey] = [Pubkey.from_string(a) for a in JITO_TIP_FALLBACK]
        self.payer: Pubkey | None = None
        self.buyback: list[Pubkey] = []

    async def rpc(self, method: str, params: list) -> Any:
        # Same chain as the desk (2026-12-10): reads fall over to the reserve RPCs when the
        # first is rate limited, an RPC in its 429 pause is skipped; a write goes to a reserve
        # only when the first refuses it with 429/5xx (2026-12-11).
        return await rpc._rpc(self.client, method, params)

    async def setup(self) -> None:
        from . import wallet
        self.payer = Pubkey.from_string(wallet.public_key())
        try:
            info = await self.rpc("getAccountInfo", [str(GLOBAL), {"encoding": "base64", "commitment": "confirmed"}])
            raw = base64.b64decode(info["value"]["data"][0])
            if raw[:8] == GLOBAL_ACCOUNT and len(raw) >= 997:
                self.fee_recipient = Pubkey.from_bytes(raw[41:73])
                mayhem = Pubkey.from_bytes(raw[483:515])
                if mayhem != Pubkey.default() and mayhem != self.fee_recipient:
                    self.mayhem_fee_recipient = mayhem
                self.buyback = [Pubkey.from_bytes(raw[741 + 32 * i:773 + 32 * i]) for i in range(8)]
        except Exception as exc:  # noqa: BLE001
            logger.warning("global lookup failed: %s", rpc.safe_reason(exc))
        if len(self.buyback) != 8 or len(set(self.buyback)) != 8 or Pubkey.default in self.buyback:
            raise RuntimeError("fastclimb: buyback fee recipients not readable from Global, refusing to trade")
        try:
            resp = await self.client.post(f"{CONFIG.fc_jito_url}/api/v1/bundles",
                                          json={"jsonrpc": "2.0", "id": 1, "method": "getTipAccounts", "params": []})
            accounts = resp.json().get("result") or []
            if accounts:
                self.tip_accounts = [Pubkey.from_string(a) for a in accounts]
        except Exception as exc:  # noqa: BLE001
            logger.info("jito tip accounts lookup failed, using list: %s", type(exc).__name__)
        await self.refresh_blockhash()

    def fee_recipient_for(self, mayhem: bool) -> Pubkey:
        """Normal coins pay Global's fee recipient; mayhem coins only accept the mayhem one
        (any other gives NotAuthorized 6000 in fee_recipient.rs)."""
        if not mayhem:
            return self.fee_recipient
        if self.mayhem_fee_recipient is None:
            raise RuntimeError("mayhem fee recipient unknown")
        return self.mayhem_fee_recipient

    async def refresh_blockhash(self) -> None:
        res = await self.rpc("getLatestBlockhash", [{"commitment": "processed"}])
        self.blockhash = Hash.from_string(res["value"]["blockhash"])

    async def blockhash_refresher(self) -> None:
        while True:
            try:
                await self.refresh_blockhash()
            except Exception as exc:  # noqa: BLE001
                logger.warning("blockhash refresh failed: %s", type(exc).__name__)
            await asyncio.sleep(1.5)

    def tip_account(self) -> Pubkey:
        return random.choice(self.tip_accounts)

    def sign(self, unsigned: bytes) -> bytes:
        from . import wallet
        return wallet.sign_versioned_tx(unsigned)

    async def send(self, signed: bytes) -> str:
        """Parallel to the RPC (no preflight) and the Jito block engine; the first accepted wins."""
        b64 = base64.b64encode(signed).decode()

        async def via_rpc() -> str:
            return await self.rpc("sendTransaction", [b64, {"encoding": "base64", "skipPreflight": True,
                                                            "maxRetries": 0}])

        async def via_jito() -> str:
            resp = await self.client.post(f"{CONFIG.fc_jito_url}/api/v1/transactions",
                                          json={"jsonrpc": "2.0", "id": 1, "method": "sendTransaction",
                                                "params": [b64, {"encoding": "base64"}]})
            data = resp.json()
            if "result" not in data:
                raise RuntimeError("jito rejected")
            return data["result"]

        results = await asyncio.gather(via_rpc(), via_jito(), return_exceptions=True)
        sigs = [r for r in results if isinstance(r, str)]
        if not sigs:
            raise RuntimeError("send failed on rpc and jito")
        return sigs[0]

    async def confirm(self, sig: str, signed: bytes, timeout: float = 15.0) -> bool:
        deadline, resend_at = time.monotonic() + timeout, time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                res = await self.rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": False}])
                st = (res.get("value") or [None])[0]
                if st:
                    if st.get("err"):
                        return False
                    if st.get("confirmationStatus") in ("confirmed", "finalized"):
                        return True
            except Exception:  # noqa: BLE001
                pass
            if time.monotonic() > resend_at:
                resend_at = time.monotonic() + 2.0
                try:
                    await self.rpc("sendTransaction", [base64.b64encode(signed).decode(),
                                                       {"encoding": "base64", "skipPreflight": True, "maxRetries": 0}])
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(0.4)
        return False

    async def sol_delta(self, sig: str) -> int | None:
        """Exact change of the burner's SOL balance in this transaction, fees, tip and rent included."""
        for _ in range(5):
            try:
                tx = await self.rpc("getTransaction", [sig, {"encoding": "json", "commitment": "confirmed",
                                                             "maxSupportedTransactionVersion": 0}])
                if tx and tx.get("meta"):
                    return int(tx["meta"]["postBalances"][0]) - int(tx["meta"]["preBalances"][0])
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(0.5)
        return None

    async def token_balance(self, mint: Pubkey, token_program: Pubkey) -> int | None:
        try:
            res = await self.rpc("getTokenAccountBalance", [str(ata(self.payer, mint, token_program)),
                                                            {"commitment": "confirmed"}])
            return int(res["value"]["amount"])
        except Exception:  # noqa: BLE001
            return None


# ----------------------------------------------------------------- positions
@dataclass
class Position:
    mint: str
    symbol: str
    creator: str
    token_program: Pubkey
    entry_price: float  # SOL per raw token
    entry_sol: float
    tokens: int
    remaining: int
    peak_price: float
    last_price: float
    opened_at: float
    last_buy_t: float
    slot0_buyers: int = 0
    entry_velocity: float = 0.0
    detect_ms: float = 0.0
    build_ms: float = 0.0
    send_ms: float = 0.0
    tp1_done: bool = False
    spent_lamports: int = 0
    received_lamports: int = 0
    next_try: float = 0.0
    sell_failures: int = 0
    vsol: int = 0
    vtoken: int = 0
    mayhem: bool = False


ORPHAN_CHECKS, ORPHAN_WAIT_S = 4, 3.0   # after an unconfirmed buy: look for the tokens 4x, 3 s apart


def sniper_size_lamports() -> int:
    """The sniper's own fixed stake; it no longer grows with STACK_SIZE_SOL (0.14 SOL losses
    on 2026-12-09 after the stack went to 0.7). Never above the core position size."""
    from .guard import LAMPORTS_PER_SOL, position_size_lamports
    core = position_size_lamports()
    if CONFIG.fc_size_sol <= 0:
        return core
    return min(core, int(CONFIG.fc_size_sol * LAMPORTS_PER_SOL))


def fit_to_wallet(size: int, balance: int) -> int:
    """With COMPOUNDER_PCT set, a snipe shrinks to that share of the free SOL (wallet minus
    reserve and Jito tip) when the wallet is too small for the fixed stake (2026-12-10, user:
    "vanaf 0.01 sol ... al coins gekocht"). 0 = too little SOL even for the minimum."""
    if CONFIG.compounder_pct <= 0:
        return size
    from .executor import compounder_size
    from .guard import LAMPORTS_PER_SOL
    free = balance - int(CONFIG.live_sol_reserve * LAMPORTS_PER_SOL) - CONFIG.fc_jito_tip_lamports
    return min(size, compounder_size(free))


def exit_decision(pos: Position, price: float, now: float) -> tuple[str, float] | None:
    """The four exit rules. Returns (reason, fraction of the remaining balance) or None."""
    if pos.entry_price <= 0 or price <= 0:
        return None
    pnl = round((price / pos.entry_price - 1) * 100, 6)
    if pnl <= -CONFIG.fc_hard_sl_pct:
        return "HARD_SL", 1.0
    if not pos.tp1_done and pnl >= CONFIG.fc_tp1_pct:
        return "TP1", CONFIG.fc_tp1_sell_pct / 100.0
    if pos.tp1_done and price <= pos.peak_price * (1 - CONFIG.fc_trail_pct / 100):
        return "TRAILING_STOP", 1.0
    if now - pos.last_buy_t >= CONFIG.fc_stagnation_seconds and pnl < CONFIG.fc_stagnation_below_pct:
        return "STAGNATION", 1.0
    return None


# -------------------------------------------------------------------- engine
class FastClimbSniperEngine:
    """Plug-in engine. `await engine.start()` returns once the background tasks run;
    `engine.get_evaluation_report()` is a JSON-serializable dict for the dashboard."""

    def __init__(self, gate: Callable[[], str | None] | None = None, buy_lock: asyncio.Lock | None = None,
                 on_signal=None, on_buy=None, on_sell=None, on_reject=None, on_circuit_breaker=None) -> None:
        self.gate = gate or (lambda: None)
        self.buy_lock = buy_lock or asyncio.Lock()
        self.cb = {"signal": on_signal, "buy": on_buy, "sell": on_sell, "reject": on_reject,
                   "breaker": on_circuit_breaker}
        self.momentum = MomentumEngine()
        self.exec = LiveExecutor()
        self.positions: dict[str, Position] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.tasks: list[asyncio.Task] = []
        self.status = "STOPPED"
        self.started_at = 0.0
        self.last_signal_latency_ms = 0.0
        self.lat_build: list[float] = []
        self.lat_send: list[float] = []
        self.closed: list[dict] = []
        self.acct_queue: asyncio.Queue = asyncio.Queue()
        self._breaker_told = False
        self.eval_db = CONFIG.fc_eval_db_path

    # ---- lifecycle
    async def start(self) -> None:
        if not CONFIG.live_trading:
            raise RuntimeError("fastclimb needs LIVE_TRADING=true")
        missing = CONFIG.require_live_prerequisites()
        if missing:
            raise RuntimeError(f"fastclimb: {missing}")
        await asyncio.to_thread(self._init_eval_db)
        await self.exec.setup()
        await self._restore()
        self.status, self.started_at = "RUNNING", time.time()
        for coro in (self._stream_loop(), self._account_loop(), self.exec.blockhash_refresher(), self._monitor_loop()):
            self.tasks.append(asyncio.create_task(coro))
        logger.info("fastclimb started (jito tip %d lamports)", CONFIG.fc_jito_tip_lamports)

    async def run(self) -> None:
        await self.start()
        await asyncio.gather(*self.tasks)

    async def stop(self) -> None:
        self.status = "STOPPED"
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        await self.exec.client.aclose()

    async def _fire(self, name: str, *args) -> None:
        cb = self.cb.get(name)
        if cb is None:
            return
        try:
            res = cb(*args)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:  # noqa: BLE001
            logger.warning("callback %s failed: %s", name, type(exc).__name__)

    # ---- websocket streams
    def _ws_url(self, failures: int = 0) -> str:
        """The stream endpoint: the first RPC's, and after a failed connect or a drop the next
        reserve RPC's (SOLANA_RPC_URL_2), in turn (2026-12-11: Helius refused the stream with
        HTTP 429; Alchemy and the public RPC also serve logsSubscribe on wss://)."""
        urls = [CONFIG.solana_rpc_url, *rpc.reserve_urls()]
        url = urls[failures % len(urls)]
        return url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)

    async def _stream_loop(self) -> None:
        backoff, failures = 1.0, 0
        while True:
            delivered = False
            try:
                url = self._ws_url(failures)
                async with websockets.connect(url, ping_interval=20, max_size=None) as ws:
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "logsSubscribe",
                                              "params": [{"mentions": [str(PUMP)]}, {"commitment": "processed"}]}))
                    logger.info("log stream on %s", rpc._host(url))   # host only
                    backoff = 1.0
                    while True:
                        # pump.fun logs arrive every second; silence means a stalled stream
                        # (2026-12-11: PublicNode accepted the subscription, then sent nothing).
                        # A silent RPC is passed over; one that delivered real logs and then
                        # dropped (mainnet-beta closes every ~30 s) is reconnected to first.
                        msg = await asyncio.wait_for(ws.recv(), STREAM_IDLE_SECONDS)
                        if not delivered and "logsNotification" in (msg if isinstance(msg, str) else msg.decode("utf-8", "replace"))[:200]:
                            delivered = True
                        await self._on_message(msg)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                logger.warning("log stream silent for %.0fs, reconnecting", STREAM_IDLE_SECONDS)
                failures += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("log stream dropped (%s), reconnecting", type(exc).__name__)
                if not delivered:
                    failures += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    async def _on_message(self, msg: str | bytes) -> None:
        try:
            data = json.loads(msg)
            res = data["params"]["result"]
            value, slot = res["value"], res["context"]["slot"]
        except (KeyError, TypeError, ValueError):
            return
        if value.get("err"):
            return
        now = time.monotonic()
        for ev in parse_logs(value.get("logs") or []):
            if ev["type"] == "create":
                verdict = self.momentum.on_create(ev, slot, now)
            else:
                self._price_update(str(ev["mint"]), ev["vsol"], ev["vtoken"], now, ev["is_buy"])
                verdict = self.momentum.on_trade(ev, slot, now)
            if verdict:
                await self._verdict(verdict, now)

    async def _verdict(self, verdict: tuple[str, Launch, str], now: float) -> None:
        kind, ln, why = verdict
        if kind == "reject":
            await self._fire("reject", ln.mint, ln.symbol, why)
            return
        self.last_signal_latency_ms = (time.monotonic() - now) * 1000
        await self._fire("signal", ln.mint, ln.symbol)
        asyncio.create_task(self._buy(ln, now))

    # ---- buying
    def _eligible(self, ln: Launch) -> str | None:
        if self.status != "RUNNING":
            return "gestopt"
        if Path(CONFIG.flatten_flag_path).exists():
            return "flatten"
        blocked = self.gate()
        if blocked:
            if "daglimiet" in blocked:
                self.status = "PAUSED_DAILY_LOSS"
            return blocked
        streak = loss_streak_pause()
        if streak:
            return streak
        locked = profit_lock()
        if locked:
            return locked
        if len(self.positions) >= CONFIG.fc_max_positions:
            return f"max {CONFIG.fc_max_positions} sniper-posities"
        if ln.mint in self.positions:
            return "al open"
        return None

    async def _buy(self, ln: Launch, detected_at: float) -> None:
        from .guard import LAMPORTS_PER_SOL, position_size_lamports
        async with self.buy_lock:
            blocked = self._eligible(ln)
            if blocked:
                if self.status == "PAUSED_DAILY_LOSS" and not self._breaker_told:
                    self._breaker_told = True
                    await self._fire("breaker", blocked)
                    alerts.notify(f"Sniper gestopt: {blocked}", key="fc-breaker", every_seconds=3600)
                db.log_event("kill", f"Sniper-koop ${ln.symbol} geblokkeerd: {blocked}", ln.mint, ln.symbol)
                return
            size = sniper_size_lamports()
            try:
                bal, info = await asyncio.gather(
                    rpc.get_sol_balance(str(self.exec.payer)),
                    self.exec.rpc("getAccountInfo", [ln.curve, {"encoding": "base64", "commitment": "processed"}]))
                creator, mayhem = curve_state(base64.b64decode(info["value"]["data"][0]))
            except Exception as exc:  # noqa: BLE001
                # fail closed: without the curve's own creator the buy would only burn the fee
                logger.warning("balance/curve check failed, no buy: %s", type(exc).__name__)
                return
            if mayhem and not CONFIG.fc_mayhem:
                return
            if str(creator) != ln.creator:
                logger.info("fastclimb: %s curve creator differs from the create event, using the curve's", ln.symbol)
            size = fit_to_wallet(size, bal)
            if not size or bal < size + int(CONFIG.live_sol_reserve * LAMPORTS_PER_SOL) + CONFIG.fc_jito_tip_lamports:
                db.log_event("kill", f"Sniper-koop ${ln.symbol}: te weinig SOL", ln.mint, ln.symbol)
                return
            mint = Pubkey.from_string(ln.mint)
            est = curve_tokens_out(ln.vsol, ln.vtoken, size)
            min_tokens = int(est * (1 - CONFIG.fc_buy_slippage_pct / 100))
            if est <= 0 or self.exec.blockhash is None:
                return
            ixs = [create_ata_instruction(self.exec.payer, self.exec.payer, mint, ln.token_program),
                   buy_instruction(self.exec.payer, mint, creator, ln.token_program,
                                   self.exec.fee_recipient_for(mayhem), size,
                                   min_tokens, buyback=self.exec.buyback)]
            try:
                unsigned = build_unsigned(self.exec.payer, ixs, self.exec.blockhash, CONFIG.fc_priority_microlamports,
                                          self.exec.tip_account(), CONFIG.fc_jito_tip_lamports)
                signed = self.exec.sign(unsigned)
                built = time.monotonic()
                sig = await self.exec.send(signed)
                sent = time.monotonic()
                ok = await self.exec.confirm(sig, signed)
            except Exception as exc:  # noqa: BLE001
                db.log_decision(ln.mint, "executor", "error", reason=f"fastclimb buy {type(exc).__name__}")
                db.log_order(ln.mint, "buy", "live", size / LAMPORTS_PER_SOL, None, 0, None, "error",
                             {"fastclimb": type(exc).__name__})
                return
            if not ok:
                ok = await self._landed_anyway(mint, ln.token_program)
            if not ok:
                db.log_order(ln.mint, "buy", "live", size / LAMPORTS_PER_SOL, None, 0, sig, "failed",
                             {"fastclimb": "not confirmed"})
                return
            delta = await self.exec.sol_delta(sig)
            tokens = await self.exec.token_balance(mint, ln.token_program) or est
            spent = -delta if delta is not None and delta < 0 else size
            entry_price = (size / tokens) if tokens else (ln.vsol / max(ln.vtoken, 1))
            now = time.monotonic()
            last3 = sum(s for t, s in ln.buys if detected_at - t <= 3.0) / 3.0
            pos = Position(mint=ln.mint, symbol=ln.symbol, creator=str(creator), token_program=ln.token_program,
                           entry_price=entry_price, entry_sol=size / LAMPORTS_PER_SOL, tokens=tokens,
                           remaining=tokens, peak_price=entry_price, last_price=entry_price, opened_at=time.time(),
                           last_buy_t=now, slot0_buyers=len(ln.slot0_buyers), entry_velocity=last3, vsol=ln.vsol, vtoken=ln.vtoken,
                           detect_ms=(built - detected_at) * 1000, build_ms=(built - detected_at) * 1000,
                           send_ms=(sent - built) * 1000, spent_lamports=spent, mayhem=mayhem)
            self.positions[ln.mint] = pos
            self.lat_build.append(pos.build_ms)
            self.lat_send.append(pos.send_ms)
            db.open_position(ln.mint, ln.symbol, entry_price, pos.entry_sol, entry_costs_sol=None, mode="pump",
                             slippage_pct=CONFIG.fc_buy_slippage_pct, agree=None)
            db.log_order(ln.mint, "buy", "live", pos.entry_sol, entry_price, 0, sig, "filled",
                         {"fastclimb": True, "spent_lamports": spent, "tokens": tokens})
            db.log_event("buy", f"Sniper kocht ${ln.symbol}", ln.mint, ln.symbol, {"size_sol": pos.entry_sol})
            alerts.notify(f"Sniper kocht ${ln.symbol}")
            await self.acct_queue.put(ln.curve)
            await self._fire("buy", ln.mint, ln.symbol, pos.entry_sol)

    # ---- exits
    def _lock(self, mint: str) -> asyncio.Lock:
        return self.locks.setdefault(mint, asyncio.Lock())

    def _price_update(self, mint: str, vsol: int, vtoken: int, now: float, is_buy: bool | None) -> None:
        pos = self.positions.get(mint)
        if pos is None or vtoken <= 0:
            return
        price = vsol / vtoken
        pos.last_price, pos.vsol, pos.vtoken = price, vsol, vtoken
        pos.peak_price = max(pos.peak_price, price)
        if is_buy:
            pos.last_buy_t = now
        decision = exit_decision(pos, price, now)
        if decision and now >= pos.next_try and not self._lock(mint).locked():
            asyncio.create_task(self._exit(pos, decision[0], decision[1]))

    async def _exit(self, pos: Position, reason: str, fraction: float) -> None:
        lock = self._lock(pos.mint)
        if lock.locked():
            return
        async with lock:
            if pos.mint not in self.positions:
                return
            mint, creator = Pubkey.from_string(pos.mint), Pubkey.from_string(pos.creator)
            bal = await self.exec.token_balance(mint, pos.token_program)
            held = bal if bal is not None else pos.remaining
            amount = held if fraction >= 1.0 else int(pos.tokens * fraction)
            amount = min(amount, held)
            if amount <= 0:
                await self._finish(pos, reason, None)
                return
            slippage = CONFIG.fc_hard_sl_slippage_pct if reason == "HARD_SL" else CONFIG.fc_sell_slippage_pct
            est = curve_sol_out(pos.vsol, pos.vtoken, amount) if pos.vsol and pos.vtoken else 0
            min_out = int(est * (1 - slippage / 100))
            try:
                if self.exec.blockhash is None:
                    raise RuntimeError("no blockhash")
                ix = sell_instruction(self.exec.payer, mint, creator, pos.token_program,
                                      self.exec.fee_recipient_for(pos.mayhem),
                                      amount, min_out, buyback=self.exec.buyback)
                urgent = reason in ("HARD_SL", "STAGNATION")
                unsigned = build_unsigned(self.exec.payer, [ix], self.exec.blockhash,
                                          CONFIG.fc_priority_microlamports * (2 if urgent else 1),
                                          self.exec.tip_account(), CONFIG.fc_jito_tip_lamports)
                signed = self.exec.sign(unsigned)
                sig = await self.exec.send(signed)
                ok = await self.exec.confirm(sig, signed)
            except Exception as exc:  # noqa: BLE001
                ok, sig = False, None
                logger.warning("sniper sell error on %s: %s", pos.mint, type(exc).__name__)
            if not ok:
                pos.sell_failures += 1
                pos.next_try = time.monotonic() + min(2.0 * pos.sell_failures, 10.0)
                db.log_event("kill", f"Sniper-verkoop ${pos.symbol} mislukt ({pos.sell_failures}x), nieuwe poging",
                             pos.mint, pos.symbol)
                if pos.sell_failures in (3, 10):
                    alerts.notify(f"LET OP: sniper-verkoop ${pos.symbol} mislukt. De bot probeert het opnieuw.",
                                  key=f"fc-sellfail:{pos.mint}", every_seconds=900)
                return
            delta = await self.exec.sol_delta(sig)
            if delta is not None:
                pos.received_lamports += max(delta, 0) if delta > 0 else 0
                if delta < 0:
                    pos.spent_lamports += -delta
            pos.remaining = max(held - amount, 0)
            pos.sell_failures = 0
            db.log_order(pos.mint, "sell", "live", pos.entry_sol * amount / max(pos.tokens, 1), pos.last_price, 0,
                         sig, "filled", {"fastclimb": True, "reason": reason, "delta_lamports": delta})
            if reason == "TP1":
                pos.tp1_done = True
            if pos.remaining <= 0 or reason != "TP1":
                await self._finish(pos, reason, sig)

    async def _finish(self, pos: Position, reason: str, sig: str | None) -> None:
        net_sol = (pos.received_lamports - pos.spent_lamports) / LAMPORTS
        pnl_pct = net_sol / pos.entry_sol * 100 if pos.entry_sol else 0.0
        self.positions.pop(pos.mint, None)
        db.close_position(pos.mint)
        db.log_exit(pos.mint, pos.symbol, reason, pos.last_price, pnl_pct, mode="pump", size_sol=pos.entry_sol,
                    gross_pnl_sol=net_sol, costs_sol=None, net_pnl_sol=net_sol, source="sniper")
        peak_pct = (pos.peak_price / pos.entry_price - 1) * 100 if pos.entry_price else 0.0
        row = {"ts": time.time(), "mint": pos.mint, "symbol": pos.symbol, "slot0_buyers": pos.slot0_buyers,
               "entry_sol_velocity": pos.entry_velocity, "detection_latency_ms": pos.detect_ms,
               "build_ms": pos.build_ms, "broadcast_ms": pos.send_ms, "exit_reason": reason,
               "entry_sol": pos.entry_sol, "realized_pnl_sol": net_sol, "pnl_pct": pnl_pct,
               "hold_seconds": time.time() - pos.opened_at, "tp1_done": int(pos.tp1_done), "peak_pnl_pct": peak_pct}
        self.closed.append(row)
        await asyncio.to_thread(self._log_trade, row)
        db.log_event("sell", f"Sniper verkocht ${pos.symbol} {net_sol:+.4f} SOL ({reason})", pos.mint, pos.symbol,
                     {"pnl_pct": pnl_pct, "net_sol": net_sol})
        alerts.notify(f"Sniper verkocht ${pos.symbol}: {net_sol:+.4f} SOL ({pnl_pct:+.0f}%, {reason})")
        await self._fire("sell", pos.mint, pos.symbol, reason, net_sol)

    async def _monitor_loop(self) -> None:
        """Stagnation, flatten and sweep, once a second; a one-line summary every 5 minutes."""
        last_report = time.monotonic()
        while True:
            await asyncio.sleep(1.0)
            now = time.monotonic()
            if now - last_report >= 300:
                last_report = now
                m = self.momentum
                logger.info("fastclimb: seen=%d passed=%d (volume %d) open=%d closed=%d rejects=%s", m.launches_seen,
                            m.passed, m.passed_volume, len(self.positions), len(self.closed),
                            {k: v for k, v in m.rejections.items() if v})
            for verdict in self.momentum.sweep(now):
                await self._fire("reject", verdict[1].mint, verdict[1].symbol, verdict[2])
            if self.status == "PAUSED_DAILY_LOSS" and not (self.gate() or "").count("daglimiet"):
                self.status, self._breaker_told = "RUNNING", False
            flatten = Path(CONFIG.flatten_flag_path).exists()
            for pos in list(self.positions.values()):
                if now < pos.next_try or self._lock(pos.mint).locked():
                    continue
                if flatten:
                    asyncio.create_task(self._exit(pos, "FLATTEN", 1.0))
                    continue
                decision = exit_decision(pos, pos.last_price, now)
                if decision:
                    asyncio.create_task(self._exit(pos, decision[0], decision[1]))

    # ---- redundant price feed: accountSubscribe on each held bonding curve
    async def _account_loop(self) -> None:
        backoff, failures = 1.0, 0
        while True:
            try:
                async with websockets.connect(self._ws_url(failures), ping_interval=20, max_size=None) as ws:
                    backoff, failures, subs, pending, nxt = 1.0, 0, {}, {}, 100
                    for p in self.positions.values():
                        self.acct_queue.put_nowait(str(bonding_curve_pda(Pubkey.from_string(p.mint))))

                    async def feeder() -> None:
                        nonlocal nxt
                        while True:
                            curve = await self.acct_queue.get()
                            nxt += 1
                            pending[nxt] = curve
                            await ws.send(json.dumps({"jsonrpc": "2.0", "id": nxt, "method": "accountSubscribe",
                                                      "params": [curve, {"encoding": "base64",
                                                                         "commitment": "processed"}]}))

                    feed = asyncio.create_task(feeder())
                    try:
                        async for msg in ws:
                            data = json.loads(msg)
                            if "id" in data and data["id"] in pending and "result" in data:
                                subs[data["result"]] = pending.pop(data["id"])
                            elif data.get("method") == "accountNotification":
                                self._on_account(data["params"], subs)
                    finally:
                        feed.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("account stream dropped (%s), reconnecting", type(exc).__name__)
                failures += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    def _on_account(self, params: dict, subs: dict) -> None:
        curve = subs.get(params.get("subscription"))
        try:
            raw = base64.b64decode(params["result"]["value"]["data"][0])
        except (KeyError, TypeError, ValueError):
            return
        if curve is None or len(raw) < 49:
            return
        vtoken, vsol = struct.unpack("<QQ", raw[8:24])
        for pos in self.positions.values():
            if str(bonding_curve_pda(Pubkey.from_string(pos.mint))) == curve:
                self._price_update(pos.mint, vsol, vtoken, time.monotonic(), None)

    async def _landed_anyway(self, mint: Pubkey, token_program: Pubkey) -> bool:
        """2026-12-11 01:33: a snipe landed on-chain while getSignatureStatuses kept answering 429,
        so it was booked as "not confirmed" and the tokens sat in the wallet without a stop.
        Before giving up, look for the tokens themselves a few times."""
        for _ in range(ORPHAN_CHECKS):
            await asyncio.sleep(ORPHAN_WAIT_S)
            if (await self.exec.token_balance(mint, token_program) or 0) > 0:
                logger.warning("sniper buy %s not confirmed in time, but the tokens arrived: position opened",
                               str(mint))
                return True
        return False

    async def _adopt_orphans(self) -> int:
        """At start: a buy booked as "not confirmed" in the last day whose tokens are in the
        wallet becomes an open sniper position again, so its stop and trail watch it."""
        from .guard import LAMPORTS_PER_SOL
        since = time.time() - 24 * 3600
        with db.connect() as conn:
            rows = conn.execute("SELECT mint, size_sol FROM orders WHERE side='buy' AND mode='live' AND "
                                "status='failed' AND ts > ? AND detail_json LIKE '%not confirmed%' "
                                "ORDER BY ts DESC", (since,)).fetchall()
        adopted, seen = 0, set()
        for mint_s, size_sol in rows:
            if mint_s in seen or db.has_open_position(mint_s) or not size_sol:
                continue
            seen.add(mint_s)
            try:
                minfo = await self.exec.rpc("getAccountInfo", [mint_s, {"encoding": "base64"}])
                program = Pubkey.from_string(minfo["value"]["owner"])
                bal = await self.exec.token_balance(Pubkey.from_string(mint_s), program)
            except Exception as exc:  # noqa: BLE001
                logger.warning("orphan check %s failed: %s", mint_s, type(exc).__name__)
                continue
            if not bal:
                continue
            entry = size_sol * LAMPORTS_PER_SOL / bal   # SOL lamports per raw token, as for a normal snipe
            db.open_position(mint_s, mint_s[:6], entry, size_sol, entry_costs_sol=None, mode="pump",
                             slippage_pct=CONFIG.fc_buy_slippage_pct, agree=None)
            db.log_event("info", f"Sniper-koop {mint_s[:6]} was toch gelukt: nu bewaakt door stop en trail",
                         mint_s, mint_s[:6])
            logger.warning("adopted sniper buy %s that was booked as not confirmed", mint_s)
            adopted += 1
        return adopted

    # ---- restart: take back open sniper positions
    async def _restore(self) -> None:
        try:
            await self._adopt_orphans()
        except Exception as exc:  # noqa: BLE001  never blocks the restore of known positions
            logger.warning("orphan adoption failed: %s", type(exc).__name__)
        for row in db.open_positions():
            if row["mode"] != "pump":
                continue
            try:
                mint = Pubkey.from_string(row["mint"])
                info = await self.exec.rpc("getAccountInfo", [str(bonding_curve_pda(mint)), {"encoding": "base64"}])
                raw = base64.b64decode(info["value"]["data"][0])
                curve_creator, mayhem = curve_state(raw)   # BondingCurve.creator, is_mayhem_mode
                creator = str(curve_creator)
                minfo = await self.exec.rpc("getAccountInfo", [row["mint"], {"encoding": "base64"}])
                program = Pubkey.from_string(minfo["value"]["owner"])
                bal = await self.exec.token_balance(mint, program) or 0
            except Exception as exc:  # noqa: BLE001
                logger.warning("could not restore sniper position %s: %s", row["mint"], type(exc).__name__)
                continue
            if bal <= 0:
                db.close_position(row["mint"])
                continue
            entry = row["entry_price_usd"] or 0.0
            self.positions[row["mint"]] = Position(
                mint=row["mint"], symbol=row["symbol"], creator=creator, token_program=program, entry_price=entry,
                entry_sol=row["size_sol"] or 0.0, tokens=bal, remaining=bal,
                peak_price=row["peak_price_usd"] or entry, last_price=row["last_price_usd"] or entry,
                opened_at=row["entry_ts"] or time.time(), last_buy_t=time.monotonic(),
                spent_lamports=int((row["size_sol"] or 0.0) * LAMPORTS), mayhem=mayhem)
            self.acct_queue.put_nowait(str(bonding_curve_pda(mint)))

    # ---- evaluation and audit log
    def _init_eval_db(self) -> None:
        Path(self.eval_db).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.eval_db) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, mint TEXT, "
                         "symbol TEXT, slot0_buyers INTEGER, entry_sol_velocity REAL, detection_latency_ms REAL, "
                         "build_ms REAL, broadcast_ms REAL, exit_reason TEXT, entry_sol REAL, realized_pnl_sol REAL, "
                         "pnl_pct REAL, hold_seconds REAL, tp1_done INTEGER, peak_pnl_pct REAL)")

    def _log_trade(self, row: dict) -> None:
        cols = ", ".join(row)
        with sqlite3.connect(self.eval_db) as conn:
            conn.execute(f"INSERT INTO trades ({cols}) VALUES ({', '.join('?' * len(row))})", list(row.values()))

    def get_evaluation_report(self) -> dict:
        trades = self.closed
        wins = [t for t in trades if t["realized_pnl_sol"] > 0]
        gross_win = sum(t["realized_pnl_sol"] for t in wins)
        gross_loss = -sum(t["realized_pnl_sol"] for t in trades if t["realized_pnl_sol"] <= 0)
        exits = {k: 0 for k in ("TP1", "TRAILING_STOP", "HARD_SL", "STAGNATION")}
        for t in trades:
            exits[t["exit_reason"]] = exits.get(t["exit_reason"], 0) + 1

        def avg(xs: list[float]) -> float:
            return round(sum(xs) / len(xs), 1) if xs else 0.0

        open_list, unreal = [], 0.0
        for p in self.positions.values():
            pnl = (p.last_price / p.entry_price - 1) * 100 if p.entry_price else 0.0
            value = p.remaining * p.last_price * (1 - FEE_GUESS) / LAMPORTS if p.last_price else 0.0
            unreal += value - p.entry_sol * p.remaining / max(p.tokens, 1)
            open_list.append({"mint": p.mint, "symbol": p.symbol, "entry_price": p.entry_price,
                              "current_price": p.last_price, "peak_price": p.peak_price,
                              "unrealized_pnl_pct": round(pnl, 1)})
        return {
            "status": self.status,
            "uptime_seconds": round(time.time() - self.started_at, 1) if self.started_at else 0,
            "funnel_metrics": {"total_launches_seen": self.momentum.launches_seen,
                               "passed_filters": self.momentum.passed,
                               "rejection_breakdown": dict(self.momentum.rejections)},
            "latency_metrics_ms": {"avg_detection_to_tx_build_ms": avg(self.lat_build),
                                   "avg_tx_broadcast_ms": avg(self.lat_send),
                                   "last_signal_latency_ms": round(self.last_signal_latency_ms, 1)},
            "performance_metrics": {
                "total_trades": len(trades),
                "win_rate_pct": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
                "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else (None if not gross_win else 999.0),
                "realized_pnl_sol": round(sum(t["realized_pnl_sol"] for t in trades), 6),
                "unrealized_pnl_sol": round(unreal, 6),
                "best_trade_pct": round(max((t["pnl_pct"] for t in trades), default=0.0), 1),
                "worst_trade_pct": round(min((t["pnl_pct"] for t in trades), default=0.0), 1),
                "exit_reason_breakdown": exits},
            "open_positions": open_list,
        }


ENGINE: FastClimbSniperEngine | None = None


START_RETRY_FIRST_S = 60
START_RETRY_MAX_S = 600


def current_report() -> dict | None:
    return ENGINE.get_evaluation_report() if ENGINE else None


async def fastclimb_loop(gate: Callable[[], str | None], buy_lock: asyncio.Lock) -> None:
    """Started by the desk loop when FASTCLIMB=true and the desk is live. A failure to start
    is logged and never touches the rest of the desk."""
    global ENGINE
    if not (CONFIG.fastclimb and CONFIG.live_trading):
        return
    wait, failed = START_RETRY_FIRST_S, False
    while True:
        ENGINE = FastClimbSniperEngine(gate=gate, buy_lock=buy_lock)
        try:
            await ENGINE.run()
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            # 2026-12-10: one HTTP 429 from the RPC at startup stopped the sniper until the next
            # deploy. Now it tries again with a growing pause; the rest of the desk runs on.
            reason = rpc.safe_reason(exc) if isinstance(exc, rpc.RPCError) else type(exc).__name__
            if isinstance(exc, RuntimeError) and str(exc).startswith("fastclimb:"):
                reason = str(exc)[:160]
            logger.error("fastclimb stopped: %s; retry in %ds", reason, wait)
            if not failed:
                db.log_event("kill", f"Sniper gestopt: {reason}. Hij probeert het opnieuw.")
                alerts.notify("Sniper gestopt door een fout. Hij probeert het zelf opnieuw; de rest van de bot "
                              "draait door.", key="fc-stop", every_seconds=3600)
            failed = True
        try:
            await ENGINE.stop()
        except Exception:  # noqa: BLE001
            pass
        ENGINE.status = "WACHT"
        await asyncio.sleep(wait)
        wait = min(wait * 2, START_RETRY_MAX_S)
