"""Draft texts for a pump.fun callout, built from what the desk itself recorded
about a coin: the guard's checks and the agents' yes-votes. Asked by the user
on 9 Dec 2026 ("af en toe thesis toevoegen"). The desk never posts anything:
the user reads the draft, edits it and decides whether to post it by hand.

Every draft says that the poster holds or held the coin and that a bot can
sell within minutes. A coin that is already sold gets a recap, not a call:
calling a coin you are out of makes followers exit liquidity."""
from __future__ import annotations

import json
import re
import sqlite3
import time

from . import db

MINT_RE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
DISCLOSURE = ("Disclosure: ik heb een positie en mijn bot handelt automatisch; "
              "hij kan binnen minuten verkopen. Geen financieel advies, DYOR.")


def _one(sql: str, args: tuple):
    with db.connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, args).fetchone()


def _all(sql: str, args: tuple):
    with db.connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, args).fetchall()


def _usd(x) -> str:
    x = float(x or 0)
    return f"${x / 1e6:.2f}M" if x >= 1e6 else f"${x / 1e3:.0f}k" if x >= 1e3 else f"${x:.0f}"


def recent(limit: int = 10) -> list[dict]:
    """Coins the desk bought, newest first, for the dashboard's picker."""
    rows = _all("SELECT mint, symbol, entry_ts, status FROM positions WHERE entry_ts IS NOT NULL "
                "ORDER BY entry_ts DESC LIMIT ?", (limit,))
    return [{"mint": r["mint"], "symbol": r["symbol"] or r["mint"][:6], "ts": r["entry_ts"],
             "open": r["status"] == "open"} for r in rows]


def _reasons(mint: str) -> list[str]:
    last = _one("SELECT MAX(ts) AS ts FROM votes WHERE mint = ?", (mint,))
    if not last or last["ts"] is None:
        return []
    rows = _all("SELECT agent, note FROM votes WHERE mint = ? AND vote = 'yes' AND ts >= ? ORDER BY agent",
                (mint, last["ts"] - 5))
    return [f"{r['agent']}: {r['note']}" if r["note"] else r["agent"] for r in rows]


def _checks(mint: str) -> list[str]:
    row = _one("SELECT detail_json FROM decisions WHERE mint = ? AND stage = 'guard' AND outcome = 'pass' "
               "ORDER BY ts DESC LIMIT 1", (mint,))
    try:
        ev = json.loads(row["detail_json"]) if row and row["detail_json"] else {}
    except ValueError:
        ev = {}
    out = []
    if ev:
        out.append("mint- en freeze-rechten ingetrokken")
    if ev.get("lp_locked_pct") is not None:
        out.append(f"LP {ev['lp_locked_pct']:.0f}% gelockt")
    if ev.get("top10_pct") is not None:
        out.append(f"top-10 houders {ev['top10_pct']:.0f}%")
    if ev.get("dev_pct") is not None:
        out.append(f"dev {ev['dev_pct']:.1f}%")
    if ev.get("liquidity_usd"):
        out.append(f"liquiditeit {_usd(ev['liquidity_usd'])}")
    return out


def draft(mint: str) -> dict | None:
    """{'kind': 'callout'|'recap', 'symbol', 'text', 'warning'} or None if unknown."""
    if not MINT_RE.fullmatch(mint or ""):
        return None
    pos = _one("SELECT symbol, entry_ts, entry_price_usd, status FROM positions WHERE mint = ?", (mint,))
    if not pos:
        return None
    symbol = pos["symbol"] or mint[:6]
    scan = _one("SELECT market_cap_usd FROM scans WHERE mint = ? AND ts <= ? ORDER BY ts DESC LIMIT 1",
                (mint, (pos["entry_ts"] or time.time()) + 60))
    mcap = f" bij {_usd(scan['market_cap_usd'])} market cap" if scan and scan["market_cap_usd"] else ""
    reasons, checks = _reasons(mint), _checks(mint)

    if pos["status"] != "open":
        ex = _one("SELECT pnl_pct, reason, ts FROM exits WHERE mint = ? ORDER BY ts DESC LIMIT 1", (mint,))
        res = f"{ex['pnl_pct']:+.1f}%" if ex and ex["pnl_pct"] is not None else "onbekend"
        mins = (ex["ts"] - pos["entry_ts"]) / 60 if ex and pos["entry_ts"] else None
        held = f" na {mins:.0f} min" if mins is not None and mins >= 1 else " binnen een minuut" if mins is not None else ""
        lines = [f"Trade-recap ${symbol}: gekocht{mcap}, verkocht{held}, resultaat {res}."]
        if reasons:
            lines.append("Waarom ik instapte: " + "; ".join(reasons[:4]) + ".")
        lines.append("Ik zit er niet meer in. Geen call, alleen een eerlijk verslag.")
        return {"kind": "recap", "symbol": symbol, "text": "\n".join(lines),
                "warning": "Al verkocht: post dit niet als call, je volgers zouden kopen waar jij uitstapte."}

    lines = [f"${symbol}{mcap}"]
    if reasons:
        lines.append("Waarom: " + "; ".join(reasons[:4]) + ".")
    if checks:
        lines.append("Gecheckt: " + ", ".join(checks) + ".")
    lines.append("Risico: memecoin, kan snel hard dalen.")
    lines.append(DISCLOSURE)
    return {"kind": "callout", "symbol": symbol, "text": "\n".join(lines),
            "warning": "Lees en pas aan voor je post. De bot kan deze coin elk moment verkopen."}
