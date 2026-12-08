"""Jupiter Swap API v2 (api.jup.ag) -- the current, non-deprecated endpoint.
quote-api.jup.ag/v6 was deprecated 1 Oct 2025; lite-api.jup.ag is being
retired. We use /swap/v2/order to get a quote+unsigned tx, sign locally in
wallet.py, and POST the signed tx to /swap/v2/execute."""
from __future__ import annotations

import base64

import httpx

from .config import CONFIG

BASE = "https://api.jup.ag"
SOL_MINT = "So11111111111111111111111111111111111111112"


def _headers() -> dict:
    headers = {"Accept": "application/json"}
    if CONFIG.jupiter_api_key:
        headers["x-api-key"] = CONFIG.jupiter_api_key
    return headers


async def get_order(input_mint: str, output_mint: str, amount_lamports: int,
                     taker_pubkey: str, slippage_bps: int) -> dict:
    """GET /swap/v2/order -- returns a quote plus an unsigned transaction
    (base64) ready to sign. Raises on HTTP error; callers must fail closed."""
    params = {
        "inputMint": input_mint,
        "outputMint": output_mint,
        "amount": amount_lamports,
        "taker": taker_pubkey,
        "slippageBps": slippage_bps,
    }
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{BASE}/swap/v2/order", params=params, headers=_headers(), timeout=20)
        resp.raise_for_status()
        return resp.json()


async def get_quote(input_mint: str, output_mint: str, amount: int) -> dict:
    """GET /swap/v2/order without a taker: a quote only, no transaction.
    Used by the Filter to check that a token can be sold again. Raises on
    HTTP error; callers must fail closed."""
    params = {"inputMint": input_mint, "outputMint": output_mint, "amount": amount}
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{BASE}/swap/v2/order", params=params, headers=_headers(), timeout=20)
        resp.raise_for_status()
        return resp.json()


async def execute_signed(signed_tx_b64: str, request_id: str) -> dict:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{BASE}/swap/v2/execute",
            json={"signedTransaction": signed_tx_b64, "requestId": request_id},
            headers=_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()


def decode_unsigned_tx(order: dict) -> bytes:
    return base64.b64decode(order["transaction"])


def encode_signed_tx(signed_bytes: bytes) -> str:
    return base64.b64encode(signed_bytes).decode()
