"""PumpPortal websocket: one connection, subscribed to migration events
(pump.fun -> PumpSwap/Raydium graduations). This is the Scout's primary feed
because the brief's age/market-cap window (30m-72h, $300k-$20M) targets
already-migrated tokens, not fresh bonding-curve launches."""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

import websockets

from ..config import CONFIG

logger = logging.getLogger("grokbot.pumpportal")

WS_URL = "wss://pumpportal.fun/api/data"


async def stream_migrations() -> AsyncIterator[dict]:
    """Yields migration event dicts forever, reconnecting on drop. Never
    raises out of the loop -- a connection error is logged and retried, since
    this is a background feed, not a request a caller is waiting on."""
    subscribe_msg = {"method": "subscribeMigration"}
    while True:
        try:
            async with websockets.connect(WS_URL, ping_interval=20, ping_timeout=20) as ws:
                await ws.send(json.dumps(subscribe_msg))
                async for raw in ws:
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(event, dict) and event.get("mint"):
                        yield event
        except Exception as exc:  # noqa: BLE001 - background feed, log and retry
            logger.warning("pumpportal ws error, reconnecting: %s", exc)
            import asyncio

            await asyncio.sleep(5)
