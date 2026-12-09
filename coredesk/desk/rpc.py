"""Raw Solana JSON-RPC calls used as ground truth for the Filter agent's hard
kill rules. Third-party security APIs (GoPlus, RugCheck) are cross-checks,
not the source of truth, per the brief's own warning that they drift and
break in quiet ways."""
from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx

from .config import CONFIG

# Addresses to exclude from holder-concentration math: AMM vaults, bonding
# curve program accounts, and the SPL burn address. Extend as needed.
KNOWN_NON_HOLDER_PREFIXES = {
    "11111111111111111111111111111111",  # system program / burn-adjacent
}


class RPCError(RuntimeError):
    """An RPC failure whose message never contains the RPC URL: a paid RPC
    URL (Helius) carries the API key, and error text ends up in the database
    and on the dashboard."""


RATE_LIMIT_WAITS = (0.4, 1.2)  # a 429 was not processed, so asking again is safe


def _rate_limited_body(resp: httpx.Response) -> bool:
    try:
        err = (resp.json() or {}).get("error") or {}
    except ValueError:
        return False
    return isinstance(err, dict) and (err.get("code") == -32429 or "rate limit" in str(err.get("message", "")).lower())


async def _rpc(client: httpx.AsyncClient, method: str, params: list) -> Any:
    for wait in (*RATE_LIMIT_WAITS, None):
        try:
            resp = await client.post(
                CONFIG.solana_rpc_url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                timeout=15,
            )
        except httpx.HTTPError as exc:
            raise RPCError(f"RPC {method}: {type(exc).__name__}") from None
        if wait is not None and resp.status_code == 200 and _rate_limited_body(resp):
            await asyncio.sleep(wait)  # some providers answer a rate limit as HTTP 200 with error -32429
            continue
        if resp.status_code != 429 or wait is None:
            break
        await asyncio.sleep(wait)
    if resp.status_code != 200:
        raise RPCError(f"RPC {method}: HTTP {resp.status_code}")
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"RPC {method} error: {data['error']}")
    return data["result"]


async def get_mint_authorities(mint: str) -> dict:
    """Returns {'mint_authority': str|None, 'freeze_authority': str|None}.
    Raises on any RPC failure -- callers must fail closed (reject the
    candidate), never assume authorities are revoked on error."""
    async with httpx.AsyncClient() as client:
        result = await _rpc(client, "getAccountInfo", [mint, {"encoding": "jsonParsed"}])
    if not result or not result.get("value"):
        raise RuntimeError(f"no account info for mint {mint}")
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
    async with httpx.AsyncClient() as client:
        result = await _rpc(client, "getTokenLargestAccounts", [mint])
        accounts = result.get("value", [])
        if not accounts:
            return []
        infos = await _rpc(client, "getMultipleAccounts",
                           [[a["address"] for a in accounts], {"encoding": "jsonParsed"}])
    holders = []
    for acc, info in zip(accounts, infos.get("value", [])):
        if not info:
            raise RuntimeError(f"no account info for holder {acc['address']}")
        owner = info["data"]["parsed"]["info"]["owner"]
        if acc["address"] in exclude_owners or owner in exclude_owners:
            continue
        holders.append({"address": acc["address"], "owner": owner, "amount": acc["amount"]})
    return holders


async def get_token_balance_raw(owner: str, mint: str) -> int:
    """Total raw (base-unit) balance of `mint` held by `owner` across all of
    its token accounts. Raises on RPC failure."""
    async with httpx.AsyncClient() as client:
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


async def wallet_bought(owner: str, mint: str, max_txs: int = 8) -> bool:
    """Did `owner` buy `mint` itself (paid SOL), rather than receive it? Looks
    at the oldest transactions of its token account(s). Raises on RPC failure."""
    async with httpx.AsyncClient() as client:
        accs = await _rpc(client, "getTokenAccountsByOwner", [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
        for acc in accs.get("value", []):
            if int(acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]) <= 0:
                continue
            sigs = await _rpc(client, "getSignaturesForAddress", [acc["pubkey"], {"limit": 50}])
            for sig in list(reversed(sigs or []))[:max_txs]:  # oldest first: the purchase that funded it
                tx = await _rpc(client, "getTransaction", [sig["signature"], {
                    "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0, "commitment": "confirmed"}])
                if bought_in_tx(tx, owner, mint):
                    return True
    return False


async def get_sol_balance(owner: str) -> int:
    """SOL balance of `owner` in lamports. Raises on RPC failure."""
    async with httpx.AsyncClient() as client:
        result = await _rpc(client, "getBalance", [owner, {"commitment": "confirmed"}])
    return int(result["value"])


async def simulate_transaction(signed_tx_b64: str) -> dict:
    """Simulates a (signed or sig-verify-disabled) transaction. Used to
    confirm a token can actually be sold before buying it."""
    async with httpx.AsyncClient() as client:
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
    async with httpx.AsyncClient() as client:
        for program in TOKEN_PROGRAMS:
            result = await _rpc(client, "getTokenAccountsByOwner",
                                [owner, {"programId": program}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
            for acc in result.get("value", []):
                info = acc["account"]["data"]["parsed"]["info"]
                out.append({"address": acc["pubkey"], "mint": info["mint"],
                            "amount": int(info["tokenAmount"]["amount"]), "program": program})
    return out


async def get_latest_blockhash() -> str:
    async with httpx.AsyncClient() as client:
        result = await _rpc(client, "getLatestBlockhash", [{"commitment": "confirmed"}])
    return result["value"]["blockhash"]


async def send_transaction(signed_tx_b64: str) -> str:
    """Sends a signed transaction with preflight on; returns the signature."""
    async with httpx.AsyncClient() as client:
        return await _rpc(client, "sendTransaction",
                          [signed_tx_b64, {"encoding": "base64", "preflightCommitment": "confirmed"}])


async def sol_change(signature: str, owner: str, tries: int = 3) -> int | None:
    """Lamports `owner` gained (+) or paid (-) in one confirmed transaction,
    fees included; None when the transaction cannot be read yet."""
    async with httpx.AsyncClient() as client:
        for attempt in range(tries):
            tx = await _rpc(client, "getTransaction",
                            [signature, {"maxSupportedTransactionVersion": 0, "commitment": "confirmed",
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
