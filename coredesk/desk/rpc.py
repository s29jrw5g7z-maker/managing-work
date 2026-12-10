"""Raw Solana JSON-RPC calls used as ground truth for the Filter agent's hard
kill rules. Third-party security APIs (GoPlus, RugCheck) are cross-checks,
not the source of truth, per the brief's own warning that they drift and
break in quiet ways."""
from __future__ import annotations

import asyncio
import re
import base64
from typing import Any

import httpx

from .config import CONFIG
from .infra import http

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


FALLBACK_USED = {"n": 0}   # reads answered by the second RPC since start (dashboard/log only)


def _busy(resp: httpx.Response) -> bool:
    return resp.status_code in (429, 502, 503, 504) or (resp.status_code == 200 and _rate_limited_body(resp))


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
    """Asks the first RPC; a read it cannot answer (rate limit, 5xx, dropped
    connection) goes to the second RPC (SOLANA_RPC_URL_2). Writes only ever go
    to the first: a timeout does not mean a transaction did not land."""
    second = CONFIG.solana_rpc_url_2 if method not in WRITES else ""
    try:
        resp = await _ask(client, method, params, CONFIG.solana_rpc_url)
    except RPCError:
        if not second:
            raise
        resp = None
    if second and (resp is None or _busy(resp)):
        try:
            alt = await _ask(client, method, params, second)
        except RPCError:
            alt = None
        if alt is not None and not _busy(alt):
            FALLBACK_USED["n"] += 1
            resp = alt
        elif resp is None:
            raise RPCError(f"RPC {method}: beide RPC's gaven geen antwoord")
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


async def get_token_balance_raw(owner: str, mint: str) -> int:
    """Total raw (base-unit) balance of `mint` held by `owner` across all of
    its token accounts. Raises on RPC failure."""
    async with http.session() as client:
        result = await _rpc(client, "getTokenAccountsByOwner",
                            [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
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


TOKEN_PROGRAMS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")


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
