"""`python main.py report`: the night report after estimated costs, and
the paper test (50+ closed paper trades, positive after costs) as information.
The user dropped that bar as a condition for going live on 2026-12-08. Read-only."""
from __future__ import annotations

import sqlite3
import time

from . import db
from .config import CONFIG

MIN_PAPER_TRADES = 50


def build(mode: str = "paper", since_ts: float = 0.0) -> dict:
    db.init_db()
    with db.connect() as conn:
        conn.row_factory = sqlite3.Row
        exits = conn.execute(
            "SELECT symbol, reason, pnl_pct, gross_pnl_sol, costs_sol, net_pnl_sol FROM exits "
            "WHERE COALESCE(mode,'paper')=? AND ts>=? ORDER BY ts", (mode, since_ts)).fetchall()
        open_n = conn.execute("SELECT COUNT(*) FROM positions WHERE status='open' AND COALESCE(mode,'paper')=?",
                              (mode,)).fetchone()[0]
        scanned = conn.execute("SELECT COUNT(DISTINCT mint) FROM scans WHERE ts>=?", (since_ts,)).fetchone()[0]
        passed = conn.execute("SELECT COUNT(DISTINCT mint) FROM decisions WHERE stage='guard' AND outcome='pass' "
                              "AND ts>=?", (since_ts,)).fetchone()[0]
    rows = [dict(e) for e in exits]
    for e in rows:  # live exits often have no cost estimate: fall back to the gross result
        e["pnl_sol"] = e["net_pnl_sol"] if e["net_pnl_sol"] is not None else (e["gross_pnl_sol"] or 0.0)
    val = [e["pnl_sol"] for e in rows]
    net = sum(val)
    wins = [v for v in val if v > 0]
    losses = [v for v in val if v <= 0]
    costed = sum(1 for e in rows if e["net_pnl_sol"] is not None)
    by_reason: dict[str, int] = {}
    for e in rows:
        by_reason[e["reason"]] = by_reason.get(e["reason"], 0) + 1
    best = max(rows, key=lambda e: e["pnl_sol"], default=None)
    worst = min(rows, key=lambda e: e["pnl_sol"], default=None)
    stack = CONFIG.stack_size_sol
    return {
        "mode": mode, "scanned": scanned, "passed_guard": passed, "closed": len(rows), "costed": costed,
        "open": open_n, "wins": len(wins), "losses": len(losses),
        "win_rate_pct": 100 * len(wins) / len(rows) if rows else 0.0,
        "gross_sol": sum(e["gross_pnl_sol"] or 0.0 for e in rows),
        "costs_sol": sum(e["costs_sol"] or 0.0 for e in rows),
        "net_sol": net, "start_sol": stack, "end_sol": stack + net,
        "multiple": (stack + net) / stack if stack else 1.0,
        "best": best, "worst": worst, "by_reason": by_reason,
        "meets_paper_bar": mode == "paper" and costed >= MIN_PAPER_TRADES and net > 0,
    }


def format_text(r: dict) -> str:
    lines = [
        f"Nachtrapport Core Desk ({'papier' if r['mode'] == 'paper' else 'live'})",
        "",
        f"Stapel:              {r['start_sol']:.4f} -> {r['end_sol']:.4f} SOL  ({r['multiple']:.2f}x)",
        f"Coins bekeken:       {r['scanned']}   door de guard: {r['passed_guard']}",
        f"Gesloten trades:     {r['closed']}   nog open: {r['open']}",
        f"Groen / rood:        {r['wins']} / {r['losses']}   ({r['win_rate_pct']:.0f}% groen)",
        f"Voor kosten:         {r['gross_sol']:+.5f} SOL",
        f"Geschatte kosten:    {-r['costs_sol']:+.5f} SOL",
        f"Na kosten:           {r['net_sol']:+.5f} SOL",
    ]
    if r["best"]:
        lines.append(f"Beste trade:         ${r['best']['symbol']} {r['best']['pnl_sol']:+.5f} SOL")
        lines.append(f"Slechtste trade:     ${r['worst']['symbol']} {r['worst']['pnl_sol']:+.5f} SOL")
    if r["by_reason"]:
        lines.append("Verkocht door:       " + ", ".join(f"{k} {v}x" for k, v in sorted(r["by_reason"].items())))
    lines.append("")
    if r["mode"] == "paper":
        if r["meets_paper_bar"]:
            lines.append(f"Paper-test gehaald ({r['costed']} trades, winst na kosten).")
        else:
            todo = max(0, MIN_PAPER_TRADES - r["costed"])
            lines.append("Paper-test nog niet gehaald (" + (f"nog {todo} trades tot 50" if todo
                                                             else "niet positief na kosten") + ").")
    lines.append(time.strftime("Gemaakt %Y-%m-%d %H:%M UTC", time.gmtime()))
    return "\n".join(lines)
