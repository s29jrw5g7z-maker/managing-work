"""The Claude agents' report on the dashboard (2026-12-10, user: "alles moet
hier gestart worden daar te zien zijn"). Claude runs the 8-agent review in
the chat and posts plain text here with CLAUDE_REPORT_TOKEN, a token that can
do nothing but replace this one report: no trading, no settings, no reads.
The dashboard shows it as text only (textContent), never as HTML."""
from __future__ import annotations

import hmac
import json
import os
import time
from pathlib import Path

from .config import CONFIG, _data_path

MAX_CHARS = 20000
PATH = Path(os.getenv("CLAUDE_REPORT_PATH", _data_path("claude_report.json")))


def token_ok(header: str | None) -> bool:
    want = os.getenv("CLAUDE_REPORT_TOKEN") or ""
    if len(want) < 24 or not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].encode(), want.encode())


def save(title: str, text: str, verdict: str = "", now: float | None = None) -> dict:
    rep = {"at": time.time() if now is None else now, "title": str(title)[:120],
           "verdict": str(verdict)[:40], "text": str(text)[:MAX_CHARS]}
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(rep, ensure_ascii=False))
    tmp.replace(PATH)
    return rep


def load() -> dict | None:
    try:
        return json.loads(PATH.read_text())
    except (OSError, ValueError):
        return None
