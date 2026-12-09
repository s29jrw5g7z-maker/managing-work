"""Optional push notifications to the phone through ntfy (free iPhone app,
no account). Set NTFY_TOPIC to a long random name and subscribe to it in the
app. Anyone who knows the topic can read the messages, so they carry only
the coin, the result and kill-switch notices, never keys or wallet data.
A failed notification never affects trading."""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from .config import CONFIG
from .infra import http

logger = logging.getLogger("desk.alerts")
_tasks: set = set()
_last_sent: dict[str, float] = {}


async def send(text: str, title: str = "Core Desk") -> None:
    if not CONFIG.ntfy_topic:
        return
    try:
        async with http.session() as client:
            await client.post(f"{CONFIG.ntfy_server.rstrip('/')}/{CONFIG.ntfy_topic}",
                              content=text.encode(), headers={"Title": title}, timeout=5)
    except Exception as exc:  # noqa: BLE001
        logger.info("notification failed: %s", type(exc).__name__)


def notify(text: str, key: str | None = None, every_seconds: float = 0) -> None:
    """Fire and forget from inside the running event loop. With a key, the
    same kind of message goes out at most once per `every_seconds`."""
    if not CONFIG.ntfy_topic:
        return
    if key is not None:
        now = time.time()
        if now - _last_sent.get(key, 0.0) < every_seconds:
            return
        _last_sent[key] = now
    try:
        task = asyncio.get_running_loop().create_task(send(text))
    except RuntimeError:
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
