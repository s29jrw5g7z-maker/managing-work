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


async def _rpc(client: httpx.AsyncClient, method: str, params: list) -> Any:
    resp = await client.post(
        CONFIG.solana_rpc_url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        timeout=15,
    )
    resp.raise_for_status()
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
    }


async def get_largest_holders(mint: str, exclude_owners: set[str] | None = None) -> list[dict]:
    """Returns the top holder accounts (address, amount) via
    getTokenLargestAccounts (top 20, Solana RPC's own cap). Callers should
    exclude known pool/vault/burn addresses before computing concentration."""
    exclude_owners = exclude_owners or set()
    async with httpx.AsyncClient() as client:
        result = await _rpc(client, "getTokenLargestAccounts", [mint])
    accounts = result.get("value", [])
    return [a for a in accounts if a["address"] not in exclude_owners]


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
