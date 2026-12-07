"""Slack alerts via an incoming webhook. Optional: without SLACK_WEBHOOK_URL
every call is a no-op. An alert failure never stops trading or exits."""
from __future__ import annotations

import logging

import httpx

from .config import CONFIG

logger = logging.getLogger("grokbot.alerts")


async def send(text: str) -> None:
    if not CONFIG.slack_webhook_url:
        return
    mode = "LIVE" if CONFIG.live_trading else "PAPER"
    try:
        async with httpx.AsyncClient() as client:
            await client.post(CONFIG.slack_webhook_url, json={"text": f"[grokbot {mode}] {text}"}, timeout=10)
    except Exception as exc:  # noqa: BLE001
        logger.warning("slack alert failed: %s", exc)
