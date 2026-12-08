"""Raw Solana JSON-RPC calls used as ground truth for the Filter agent's hard
kill rules. Third-party security APIs (GoPlus, RugCheck) are cross-checks,
not the source of truth, per the brief's own warning that they drift and
break in quiet ways."""
from __future__ import annotations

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


async def _rpc(client: httpx.AsyncClient, method: str, params: list) -> Any:
    try:
        resp = await client.post(
            CONFIG.solana_rpc_url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=15,
        )
    except httpx.HTTPError as exc:
        raise RPCError(f"RPC {method}: {type(exc).__name__}") from None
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


def decode_base64_tx(tx_b64: str) -> bytes:
    return base64.b64decode(tx_b64)
