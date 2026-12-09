"""Jupiter Swap API v2 (api.jup.ag) -- the current, non-deprecated endpoint.
quote-api.jup.ag/v6 was deprecated 1 Oct 2025; lite-api.jup.ag is being
retired. We use /swap/v2/order to get a quote+unsigned tx, sign locally in
wallet.py, and POST the signed tx to /swap/v2/execute."""
from __future__ import annotations

import asyncio
import base64
import time

import httpx

from .config import CONFIG

BASE = "https://api.jup.ag"
SOL_MINT = "So11111111111111111111111111111111111111112"


_lock = asyncio.Lock()
_last_call = 0.0


async def _throttle() -> None:
    """Keyless Jupiter allows about one request per two seconds, with a key
    about one per second. Every call waits its turn here, so back-to-back
    coins never trip a 429 (which the guard would treat as a reject)."""
    global _last_call
    async with _lock:
        interval = 1.1 if CONFIG.jupiter_api_key else 2.1
        wait = interval - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call = time.monotonic()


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
    await _throttle()
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{BASE}/swap/v2/order", params=params, headers=_headers(), timeout=20)
        resp.raise_for_status()
        return resp.json()


async def get_quote(input_mint: str, output_mint: str, amount: int) -> dict:
    """GET /swap/v2/order without a taker: a quote only, no transaction.
    Used by the Filter to check that a token can be sold again. Raises on
    HTTP error; callers must fail closed."""
    params = {"inputMint": input_mint, "outputMint": output_mint, "amount": amount}
    await _throttle()
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{BASE}/swap/v2/order", params=params, headers=_headers(), timeout=20)
        resp.raise_for_status()
        return resp.json()


async def execute_signed(signed_tx_b64: str, request_id: str) -> dict:
    await _throttle()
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


PRICE_URL = "https://api.jup.ag/price/v3"
PRICE_PAUSE_MIN, PRICE_PAUSE_MAX = 30.0, 300.0
_price_pause = {"until": 0.0, "wait": 0.0}


class PricePaused(RuntimeError):
    """The price API answered with an HTTP error, or is resting after one.
    The text names only the status code, never the URL."""


async def get_prices(mints: list[str]) -> dict[str, float]:
    """USD prices from Jupiter Price API v3, built from on-chain swaps and
    fresher than DexScreener's pair cache. Sent without the API key so it
    never eats the swap rate limit. Raises on HTTP error."""
    if not mints:
        return {}
    now = time.time()
    if now < _price_pause["until"]:
        raise PricePaused(f"resting {int(_price_pause['until'] - now)}s")
    async with httpx.AsyncClient() as client:
        resp = await client.get(PRICE_URL, params={"ids": ",".join(mints[:50])},
                                headers={"Accept": "application/json"}, timeout=8)
    if resp.status_code >= 400:
        # On Railway every call failed (2026-12-09) while the risk loop kept
        # asking every 3 s: rest 30 s, doubling up to 5 minutes, and say which code.
        _price_pause["wait"] = min(PRICE_PAUSE_MAX, max(PRICE_PAUSE_MIN, _price_pause["wait"] * 2))
        _price_pause["until"] = time.time() + _price_pause["wait"]
        raise PricePaused(f"HTTP {resp.status_code}, resting {int(_price_pause['wait'])}s")
    _price_pause["wait"] = 0.0
    data = resp.json() or {}
    out = {}
    for mint, info in data.items():
        try:
            price = float((info or {}).get("usdPrice") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0:
            out[mint] = price
    return out
