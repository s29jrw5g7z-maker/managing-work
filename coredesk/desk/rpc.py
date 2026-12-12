"""Raw Solana JSON-RPC calls used as ground truth for the Filter agent's hard
kill rules. Third-party security APIs (GoPlus, RugCheck) are cross-checks,
not the source of truth, per the brief's own warning that they drift and
break in quiet ways."""
from __future__ import annotations

import asyncio
import logging
import re
import time
import base64
from typing import Any

import httpx

from .config import CONFIG
from .infra import http

logger = logging.getLogger(__name__)

# Addresses to exclude from holder-concentration math: AMM vaults, bonding
# curve program accounts, and the SPL burn address. Extend as needed.
KNOWN_NON_HOLDER_PREFIXES = {
    "11111111111111111111111111111111",  # system program / burn-adjacent
}


class RPCError(RuntimeError):
    """An RPC failure whose message never contains the RPC URL: a paid RPC
    URL (Helius) carries the API key, and error text ends up in the database
    and on the dashboard."""


_SECRETISH = re.compile(r"(https?://\S+|api[-_]?key=\S+|[A-Za-z0-9]{32,})", re.I)


def safe_reason(exc: BaseException) -> str:
    """What to log for a failure: an RPCError's own text (method and HTTP status or the RPC's
    error object, never the URL), with anything that looks like a URL or key masked anyway;
    any other exception only by its class name."""
    if isinstance(exc, RPCError):
        return _SECRETISH.sub("***", str(exc))[:200]
    return type(exc).__name__


RATE_LIMIT_WAITS = (0.4, 1.2)  # a 429 was not processed, so asking again is safe


def _rate_limited_body(resp: httpx.Response) -> bool:
    try:
        err = (resp.json() or {}).get("error") or {}
    except ValueError:
        return False
    return isinstance(err, dict) and (err.get("code") == -32429 or "rate limit" in str(err.get("message", "")).lower())


WRITES = {"sendTransaction"}  # never sent twice: a timeout does not mean it did not land


async def _post(client: httpx.AsyncClient, method: str, params: list, url: str | None = None) -> httpx.Response:
    """One POST; a read that timed out or lost its connection is asked once more
    (2026-12-09 audit: one dropped socket failed a whole guard pass or COPY's vote).
    A write is never sent twice: a timeout does not mean it did not land."""
    tries = 1 if method in WRITES else 2
    for attempt in range(tries):
        try:
            return await client.post(url or CONFIG.solana_rpc_url, timeout=15,
                                     json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        except httpx.TransportError as exc:
            if attempt + 1 >= tries:
                raise RPCError(f"RPC {method}: {type(exc).__name__}") from None
            await asyncio.sleep(0.5)
        except httpx.HTTPError as exc:
            raise RPCError(f"RPC {method}: {type(exc).__name__}") from None
    raise RPCError(f"RPC {method}: no answer")


FALLBACK_USED = {"n": 0}   # reads answered by a reserve RPC since start (dashboard/log only)

# Circuit breaker per RPC (2026-12-10, free-stack plan): an RPC that answers 429 or 5xx is
# skipped for a while instead of being asked (and retried) on every read. The pause starts at
# 15 s and doubles up to 10 min while it keeps failing; one good answer resets it. Writes never
# skip the first RPC. Counters are shown on the dashboard by host name only, never the URL
# (a Helius or Alchemy URL carries the API key).
COOL_START, COOL_MAX = 15.0, 600.0
FAILOVER_STATUS = (401, 403, 429, 502, 503, 504)   # dead key or overloaded: ask the next RPC
_HEALTH: dict[str, dict] = {}   # keyed by full URL in memory only; never returned as is
# Free RPCs refuse some heavy "indexed" reads (2026-12-11: PublicNode 403 "Indexed requests require
# a personal token" on getTokenLargestAccounts, Pocket -32010 "excluded from account secondary
# indexes"). That refusal is about the method, not the RPC: skip that RPC for that method for an
# hour, ask the next one, and do not pause it for the reads it does serve.
DECLINE_SECONDS = 3600.0
DECLINE_MARKERS = ("personal token", "request blocked", "request declined", "declined",
                   "excluded from account secondary indexes", "method not found", "not supported",
                   "not available on")
_DECLINED: dict[tuple[str, str], float] = {}


def _host(url: str) -> str:
    from urllib.parse import urlparse
    try:
        return urlparse(url).hostname or "?"
    except ValueError:
        return "?"


def _stat(url: str) -> dict:
    st = _HEALTH.get(url)
    if st is None:
        st = _HEALTH[url] = {"host": _host(url), "calls": 0, "ok": 0, "busy": 0, "err": 0,
                             "until": 0.0, "pause": 0.0, "order": len(_HEALTH)}
    return st


def _cool(url: str) -> None:
    st = _stat(url)
    st["pause"] = min(COOL_MAX, max(COOL_START, st["pause"] * 2))
    st["until"] = time.monotonic() + st["pause"]


def _healthy(url: str) -> None:
    st = _stat(url)
    st["ok"] += 1
    st["pause"] = 0.0
    st["until"] = 0.0


def reserve_urls() -> list[str]:
    return [u for u in (CONFIG.solana_rpc_url_2 or "").split(",") if u]


def health_rows() -> list[dict]:
    """One dashboard row per RPC: host name, calls, good, busy (429/5xx), errors, pause left."""
    now = time.monotonic()
    rows = []
    for url in [CONFIG.solana_rpc_url, *reserve_urls()]:
        st = _stat(url)
        left = max(0, round(st["until"] - now))
        state = "oud" if left else ("vers" if st["ok"] else ("fout" if st["busy"] or st["err"] else "onbekend"))
        note = (f"{st['calls']} vragen: {st['ok']} goed, {st['busy']} bezet (429/5xx), {st['err']} fout"
                + (f"; overgeslagen nog {left}s" if left else ""))
        rows.append({"name": "RPC " + st["host"] + (" (hoofd)" if url == CONFIG.solana_rpc_url else ""),
                     "age_s": None, "state": state, "note": note})
    return rows


def _declined(resp: httpx.Response) -> bool:
    """This RPC does not serve this method at all (see DECLINE_MARKERS), as opposed to being busy."""
    if resp.status_code not in (200, 400, 402, 403, 405):
        return False
    try:
        text = resp.text.lower()
    except Exception:  # noqa: BLE001
        return False
    if resp.status_code == 200 and '"error"' not in text:
        return False
    return any(m in text for m in DECLINE_MARKERS)


def _busy(resp: httpx.Response) -> bool:
    return resp.status_code in FAILOVER_STATUS or (resp.status_code == 200 and _rate_limited_body(resp))


async def _ask(client: httpx.AsyncClient, method: str, params: list, url: str) -> httpx.Response:
    for wait in (*RATE_LIMIT_WAITS, None):
        resp = await _post(client, method, params, url)
        if wait is not None and resp.status_code == 200 and _rate_limited_body(resp):
            await asyncio.sleep(wait)  # some providers answer a rate limit as HTTP 200 with error -32429
            continue
        if resp.status_code != 429 or wait is None:
            break
        await asyncio.sleep(wait)
    return resp


async def _rpc(client: httpx.AsyncClient, method: str, params: list) -> Any:
    """Asks the first RPC; a read it cannot answer (rate limit, 5xx, dead key, dropped
    connection) goes to the reserve RPCs (SOLANA_RPC_URL_2, comma-separated) in order.
    An RPC in its 429 pause is skipped; if all are paused the first is asked anyway.
    Writes always go to the first first; only when it refuses them outright (429/5xx answer, so
    the transaction was not taken) do they go to a reserve (2026-12-11: Helius answered 429 to
    every sendTransaction). A dropped connection on a write is never retried elsewhere: it may
    have landed. A real JSON-RPC answer (also an error) is final: no second opinion, fail closed."""
    write = method in WRITES
    chain = [CONFIG.solana_rpc_url] + reserve_urls()
    now = time.monotonic()
    if write:
        usable = chain
    else:
        served = [u for u in chain if _DECLINED.get((u, method), 0.0) <= now] or chain[:1]
        usable = [u for u in served if _stat(u)["until"] <= now] or served[:1]
    resp = last = None
    for i, url in enumerate(usable):
        st = _stat(url)
        st["calls"] += 1
        try:
            got = await _ask(client, method, params, url)
        except RPCError:
            st["err"] += 1
            if len(usable) == 1 or write:
                raise
            continue
        if not write and len(usable) > 1 and _declined(got):
            _DECLINED[(url, method)] = time.monotonic() + DECLINE_SECONDS   # method only; no pause
            last = got
            continue
        if _busy(got):
            st["busy"] += 1
            _cool(url)
            last = got
            continue
        _healthy(url)
        if i > 0 or url != CONFIG.solana_rpc_url:
            FALLBACK_USED["n"] += 1
        resp = got
        break
    if resp is None:
        if last is None:
            raise RPCError(f"RPC {method}: geen RPC gaf antwoord")
        resp = last
    if resp.status_code != 200:
        raise RPCError(f"RPC {method}: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError:
        raise RPCError(f"RPC {method}: geen JSON") from None
    if "error" in data:
        raise RPCError(f"RPC {method} error: {str(data['error'])[:200]}")
    return data["result"]


async def get_mint_authorities(mint: str) -> dict:
    """Returns {'mint_authority': str|None, 'freeze_authority': str|None}.
    Raises on any RPC failure -- callers must fail closed (reject the
    candidate), never assume authorities are revoked on error."""
    async with http.session() as client:
        result = await _rpc(client, "getAccountInfo", [mint, {"encoding": "jsonParsed"}])
    if not result or not result.get("value"):
        raise RPCError(f"no account info for mint {mint}")
    parsed = result["value"]["data"]["parsed"]["info"]
    return {
        "mint_authority": parsed.get("mintAuthority"),
        "freeze_authority": parsed.get("freezeAuthority"),
        "supply": parsed.get("supply"),
        "decimals": parsed.get("decimals"),
        # Token program that owns the mint, and its Token-2022 extensions (if any).
        "program": result["value"].get("owner"),
        "extensions": [e.get("extension") for e in parsed.get("extensions", [])],
    }


async def get_largest_holders(mint: str, exclude_owners: set[str] | None = None) -> list[dict]:
    """Returns the top holder token accounts (address, owner, amount) via
    getTokenLargestAccounts (top 20, Solana RPC's own cap). Those are token
    account addresses, so a pool's vault shows up under its own address; the
    owner of each account is looked up and accounts whose owner (or address)
    is in `exclude_owners` (pools, vaults) are dropped."""
    exclude_owners = exclude_owners or set()
    async with http.session() as client:
        result = await _rpc(client, "getTokenLargestAccounts", [mint])
        accounts = result.get("value", [])
        if not accounts:
            return []
        infos = await _rpc(client, "getMultipleAccounts",
                           [[a["address"] for a in accounts], {"encoding": "jsonParsed"}])
    holders = []
    for acc, info in zip(accounts, infos.get("value", [])):
        if not info:
            raise RPCError(f"no account info for holder {acc['address']}")
        owner = info["data"]["parsed"]["info"]["owner"]
        if acc["address"] in exclude_owners or owner in exclude_owners:
            continue
        holders.append({"address": acc["address"], "owner": owner, "amount": acc["amount"]})
    return holders


TOKEN_PROGRAMS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"


def associated_token_addresses(owner: str, mint: str) -> list[str]:
    """The owner's associated token account for `mint`, under both token programs."""
    from solders.pubkey import Pubkey
    o, m, ata = Pubkey.from_string(owner), Pubkey.from_string(mint), Pubkey.from_string(ATA_PROGRAM)
    return [str(Pubkey.find_program_address([bytes(o), bytes(Pubkey.from_string(p)), bytes(m)], ata)[0])
            for p in TOKEN_PROGRAMS]


async def get_token_balance_raw(owner: str, mint: str) -> int:
    """Total raw (base-unit) balance of `mint` held by `owner` across all of
    its token accounts. Raises on RPC failure.

    Free RPCs refuse getTokenAccountsByOwner for Token-2022 (2026-12-11: PublicNode "request
    blocked", Pocket -32010). Then the owner's associated token accounts are read directly
    (getMultipleAccounts needs no index). Swaps and pump buys use those accounts; a token
    account outside them is missed only in that fallback."""
    async with http.session() as client:
        try:
            result = await _rpc(client, "getTokenAccountsByOwner",
                                [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
        except RPCError as exc:
            logger.info("token balance: getTokenAccountsByOwner refused (%s), reading the ATAs", safe_reason(exc))
            infos = await _rpc(client, "getMultipleAccounts",
                               [associated_token_addresses(owner, mint), {"encoding": "jsonParsed"}])
            total = 0
            for info in infos.get("value") or []:
                parsed = ((info or {}).get("data") or {}).get("parsed") or {}
                if (parsed.get("info") or {}).get("mint") == mint:
                    total += int(parsed["info"]["tokenAmount"]["amount"])
            return total
    total = 0
    for acc in result.get("value", []):
        total += int(acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"])
    return total


MIN_BUY_LAMPORTS = 1_000_000  # 0.001 SOL: below this a "buy" is dust, not a purchase


def bought_in_tx(tx: dict | None, owner: str, mint: str) -> bool:
    """True when `owner` paid for this transaction, received `mint`, and spent
    SOL beyond the fee: a purchase, not an airdrop sent by someone else."""
    if not tx or (tx.get("meta") or {}).get("err") is not None:
        return False
    meta = tx["meta"]
    keys = ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []
    if not keys:
        return False
    payer = keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]
    if payer != owner:
        return False

    def held(balances) -> int:
        return sum(int(b["uiTokenAmount"]["amount"]) for b in balances or []
                   if b.get("mint") == mint and b.get("owner") == owner)

    if held(meta.get("postTokenBalances")) <= held(meta.get("preTokenBalances")):
        return False
    spent = meta["preBalances"][0] - meta["postBalances"][0] - int(meta.get("fee") or 0)
    wsol = "So11111111111111111111111111111111111111112"

    def wsol_held(balances) -> int:
        return sum(int(b["uiTokenAmount"]["amount"]) for b in balances or []
                   if b.get("mint") == wsol and b.get("owner") == owner)

    spent += wsol_held(meta.get("preTokenBalances")) - wsol_held(meta.get("postTokenBalances"))
    return spent >= MIN_BUY_LAMPORTS


QUOTE_MINTS = {"So11111111111111111111111111111111111111112",   # wSOL
               "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",   # USDC
               "Es9vMFrzaCERmJfrF4H8FYD4KCoNkY11McCe8BenwNYB"}   # USDT


def buys_in_tx(tx: dict | None, owner: str) -> list[tuple[str, int]]:
    """Every coin `owner` bought in this transaction: [(mint, lamports spent)].
    A buy means owner paid for the transaction, holds more of the coin after
    it, and spent SOL (or wSOL) beyond the fee. Airdrops and sells are not buys."""
    if not tx or (tx.get("meta") or {}).get("err") is not None:
        return []
    meta = tx["meta"]
    keys = ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []
    if not keys:
        return []
    payer = keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]
    if payer != owner:
        return []

    def held(balances) -> dict[str, int]:
        out: dict[str, int] = {}
        for b in balances or []:
            if b.get("owner") == owner:
                out[b["mint"]] = out.get(b["mint"], 0) + int(b["uiTokenAmount"]["amount"])
        return out

    pre, post = held(meta.get("preTokenBalances")), held(meta.get("postTokenBalances"))
    wsol = "So11111111111111111111111111111111111111112"
    spent = meta["preBalances"][0] - meta["postBalances"][0] - int(meta.get("fee") or 0)
    spent += pre.get(wsol, 0) - post.get(wsol, 0)
    if spent < MIN_BUY_LAMPORTS:
        return []
    gained = [m for m, amt in post.items() if amt > pre.get(m, 0) and m not in QUOTE_MINTS]
    return [(m, spent) for m in gained][:1] if len(gained) == 1 else []


def sells_in_tx(tx: dict | None, owner: str) -> list[str]:
    """Coins `owner` sold in this transaction: it paid for it, got SOL (or
    wSOL) back beyond the fee, and holds at most half of what it held before.
    A transfer to another wallet brings no SOL back, so it is not a sell."""
    if not tx or (tx.get("meta") or {}).get("err") is not None:
        return []
    meta = tx["meta"]
    keys = ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []
    if not keys:
        return []
    payer = keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]
    if payer != owner:
        return []

    def held(balances) -> dict[str, int]:
        out: dict[str, int] = {}
        for b in balances or []:
            if b.get("owner") == owner:
                out[b["mint"]] = out.get(b["mint"], 0) + int(b["uiTokenAmount"]["amount"])
        return out

    pre, post = held(meta.get("preTokenBalances")), held(meta.get("postTokenBalances"))
    wsol = "So11111111111111111111111111111111111111112"
    got = meta["postBalances"][0] - meta["preBalances"][0] + int(meta.get("fee") or 0)
    got += post.get(wsol, 0) - pre.get(wsol, 0)
    if got < MIN_BUY_LAMPORTS:
        return []
    return [m for m, amt in pre.items() if m not in QUOTE_MINTS and amt > 0 and post.get(m, 0) * 2 <= amt]


async def recent_signatures(address: str, limit: int = 10) -> list[dict]:
    async with http.session() as client:
        return await _rpc(client, "getSignaturesForAddress", [address, {"limit": limit}]) or []


async def get_parsed_transaction(signature: str) -> dict | None:
    async with http.session() as client:
        return await _rpc(client, "getTransaction", [signature, {
            "encoding": "jsonParsed", "maxSupportedTransactionVersion": 1, "commitment": "confirmed"}])


SIG_PAGES = 3   # up to 300 signatures back to find the account's first transaction


async def wallet_bought(owner: str, mint: str, max_txs: int = 8) -> bool:
    """Did `owner` buy `mint` itself (paid SOL), rather than receive it? Looks
    at the oldest transactions of its token account(s). Raises on RPC failure.

    The oldest transactions are found by paging back (2026-12-09 audit: only the
    newest 50 were read, so a wallet that traded the coin often looked "airdropped")."""
    async with http.session() as client:
        accs = await _rpc(client, "getTokenAccountsByOwner", [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
        for acc in accs.get("value", []):
            if int(acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]) <= 0:
                continue
            sigs: list[dict] = []
            before = None
            for _ in range(SIG_PAGES):
                opts = {"limit": 100, **({"before": before} if before else {})}
                page = await _rpc(client, "getSignaturesForAddress", [acc["pubkey"], opts]) or []
                sigs.extend(page)
                if len(page) < 100:
                    break
                before = page[-1]["signature"]
            for sig in list(reversed(sigs))[:max_txs]:  # oldest first: the purchase that funded it
                tx = await _rpc(client, "getTransaction", [sig["signature"], {
                    "encoding": "jsonParsed", "maxSupportedTransactionVersion": 1, "commitment": "confirmed"}])
                if bought_in_tx(tx, owner, mint):
                    return True
    return False


async def get_sol_balance(owner: str) -> int:
    """SOL balance of `owner` in lamports. Raises on RPC failure."""
    async with http.session() as client:
        result = await _rpc(client, "getBalance", [owner, {"commitment": "confirmed"}])
    return int(result["value"])


async def simulate_transaction(signed_tx_b64: str) -> dict:
    """Simulates a (signed or sig-verify-disabled) transaction. Used to
    confirm a token can actually be sold before buying it."""
    async with http.session() as client:
        result = await _rpc(
            client,
            "simulateTransaction",
            [signed_tx_b64, {"encoding": "base64", "sigVerify": False, "replaceRecentBlockhash": True}],
        )
    return result.get("value", {})




async def get_token_accounts(owner: str) -> list[dict]:
    """Every token account of `owner` in both token programs:
    [{'address', 'mint', 'amount' (raw int), 'program'}]. Raises on RPC failure."""
    out = []
    async with http.session() as client:
        for program in TOKEN_PROGRAMS:
            result = await _rpc(client, "getTokenAccountsByOwner",
                                [owner, {"programId": program}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
            for acc in result.get("value", []):
                info = acc["account"]["data"]["parsed"]["info"]
                out.append({"address": acc["pubkey"], "mint": info["mint"],
                            "amount": int(info["tokenAmount"]["amount"]), "program": program,
                            "ui": float(info["tokenAmount"].get("uiAmount") or 0)})
    return out


async def get_latest_blockhash() -> str:
    async with http.session() as client:
        result = await _rpc(client, "getLatestBlockhash", [{"commitment": "confirmed"}])
    return result["value"]["blockhash"]


async def send_transaction(signed_tx_b64: str) -> str:
    """Sends a signed transaction with preflight on; returns the signature."""
    async with http.session() as client:
        return await _rpc(client, "sendTransaction",
                          [signed_tx_b64, {"encoding": "base64", "preflightCommitment": "confirmed"}])


async def sol_change(signature: str, owner: str, tries: int = 3) -> int | None:
    """Lamports `owner` gained (+) or paid (-) in one confirmed transaction,
    fees included; None when the transaction cannot be read yet."""
    async with http.session() as client:
        for attempt in range(tries):
            tx = await _rpc(client, "getTransaction",
                            [signature, {"maxSupportedTransactionVersion": 1, "commitment": "confirmed",
                                         "encoding": "json"}])
            if tx and tx.get("meta"):
                keys = tx["transaction"]["message"]["accountKeys"]
                if owner not in keys:
                    return None
                i = keys.index(owner)
                return int(tx["meta"]["postBalances"][i]) - int(tx["meta"]["preBalances"][i])
            if attempt < tries - 1:
                await asyncio.sleep(1.5)
    return None


def decode_base64_tx(tx_b64: str) -> bytes:
    return base64.b64decode(tx_b64)
