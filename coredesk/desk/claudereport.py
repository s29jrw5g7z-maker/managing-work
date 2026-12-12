"""The Claude agents' report on the dashboard (2026-12-10, user: "alles moet
hier gestart worden daar te zien zijn"). Claude runs the 8-agent review in
the chat and posts plain text here with CLAUDE_REPORT_TOKEN, a token that can
do nothing but replace this one report: no trading, no settings, no reads.
The dashboard shows it as text only (textContent), never as HTML."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path

from .config import CONFIG, _data_path

MAX_CHARS = 20000
PATH = Path(os.getenv("CLAUDE_REPORT_PATH", _data_path("claude_report.json")))


def token_ok(header: str | None) -> bool:
    """CLAUDE_REPORT_TOKEN_SHA256 (hex sha256 of the token) is preferred: then
    Railway holds only the hash and the token itself never leaves Claude's
    session. CLAUDE_REPORT_TOKEN (the plain token, 24+ chars) also works."""
    if not header or not header.startswith("Bearer "):
        return False
    got = header[7:].encode()
    want_hash = (os.getenv("CLAUDE_REPORT_TOKEN_SHA256") or "").strip().lower()
    if len(want_hash) == 64 and len(got) >= 24:
        return hmac.compare_digest(hashlib.sha256(got).hexdigest(), want_hash)
    want = os.getenv("CLAUDE_REPORT_TOKEN") or ""
    return len(want) >= 24 and hmac.compare_digest(got, want.encode())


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


# --------------------------------------------------- report from GitHub (2026-12-12)
# User chose a scheduled Claude task every 4 hours ("Geplande taak hier", "Elke 4 uur").
# That task has no dashboard login and no report token: it commits the report to
# the branch claude/coredesk-reports (Railway does not deploy from it) and this loop
# fetches it. Reading needs no secret; only someone with push access can write it.
# Set CLAUDE_REPORT_URL="" to switch the fetch off.
REMOTE_URL = os.getenv(
    "CLAUDE_REPORT_URL",
    "https://raw.githubusercontent.com/s29jrw5g7z-maker/managing-work/"
    "claude/coredesk-reports/coredesk/reports/latest.json")
POLL_SECONDS = 600
MAX_BYTES = 64 * 1024


def accept_remote(data, current: dict | None, now: float | None = None) -> dict | None:
    """The fetched report when it is valid and newer than the one shown, else None."""
    now = time.time() if now is None else now
    if not isinstance(data, dict):
        return None
    at, text = data.get("at"), data.get("text")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not isinstance(text, str) or not text.strip():
        return None
    if at > now + 3600 or at < now - 30 * 86400:
        return None
    if current and isinstance(current.get("at"), (int, float)) and at <= current["at"]:
        return None
    return {"at": float(at), "title": str(data.get("title") or "Claude-agents"),
            "verdict": str(data.get("verdict") or ""), "text": text}


async def fetch_once(url: str | None = None) -> dict | None:
    """One fetch; saves and returns the report when it is new. Never raises."""
    from .infra import http

    url = REMOTE_URL if url is None else url
    if not url:
        return None
    try:
        async with http.session() as c:
            r = await c.get(url, headers={"Cache-Control": "no-cache"})
        if r.status_code != 200 or len(r.content) > MAX_BYTES:
            return None
        rep = accept_remote(r.json(), load())
    except Exception:  # noqa: BLE001  network or JSON trouble: keep the report we have
        return None
    if rep is None:
        return None
    return save(rep["title"], rep["text"], rep["verdict"], now=rep["at"])


async def remote_loop() -> None:
    import asyncio

    from . import db

    while REMOTE_URL:
        rep = await fetch_once()
        if rep:
            db.log_event("info", f"Nieuw rapport van de Claude-agents: {rep['title']}")
        await asyncio.sleep(POLL_SECONDS)
