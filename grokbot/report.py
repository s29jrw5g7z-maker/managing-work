"""`python main.py report`: the paper-trading result after estimated costs,
and whether it meets the agreed bar for going live (50+ closed paper trades,
positive after costs). Reads data/grokbot.db only; changes nothing."""
from __future__ import annotations

import sqlite3

from . import db
from .config import CONFIG

MIN_PAPER_TRADES = 50


def build_report(mode: str = "paper") -> dict:
    db.init_db()
    with db.connect() as conn:
        conn.row_factory = sqlite3.Row
        exits = conn.execute(
            "SELECT reason, pnl_pct, gross_pnl_sol, costs_sol, net_pnl_sol FROM exits "
            "WHERE COALESCE(mode, 'paper') = ? ORDER BY ts", (mode,)
        ).fetchall()
        open_count = conn.execute(
            "SELECT COUNT(*) FROM positions WHERE status='open' AND COALESCE(mode, 'paper') = ?", (mode,)
        ).fetchone()[0]

    costed = [e for e in exits if e["net_pnl_sol"] is not None]
    wins = [e["net_pnl_sol"] for e in costed if e["net_pnl_sol"] > 0]
    losses = [e["net_pnl_sol"] for e in costed if e["net_pnl_sol"] <= 0]
    net = sum(e["net_pnl_sol"] for e in costed)
    by_reason: dict[str, int] = {}
    for e in exits:
        by_reason[e["reason"]] = by_reason.get(e["reason"], 0) + 1

    return {
        "mode": mode,
        "closed": len(exits),
        "costed": len(costed),
        "without_costs": len(exits) - len(costed),
        "open": open_count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": (100 * len(wins) / len(costed)) if costed else 0.0,
        "gross_sol": sum(e["gross_pnl_sol"] or 0.0 for e in costed),
        "costs_sol": sum(e["costs_sol"] or 0.0 for e in costed),
        "net_sol": net,
        "net_pct_of_stack": (100 * net / CONFIG.stack_size_sol) if CONFIG.stack_size_sol else 0.0,
        "avg_win_sol": (sum(wins) / len(wins)) if wins else 0.0,
        "avg_loss_sol": (sum(losses) / len(losses)) if losses else 0.0,
        "by_reason": by_reason,
        "meets_paper_bar": mode == "paper" and len(costed) >= MIN_PAPER_TRADES and net > 0,
    }


def format_report(r: dict) -> str:
    lines = [
        f"grokbot rapport ({r['mode']} mode)",
        "",
        f"Gesloten trades:        {r['closed']}   (nog open: {r['open']})",
    ]
    if r["without_costs"]:
        lines.append(f"  waarvan zonder kosten: {r['without_costs']} (van voor deze versie, niet meegeteld)")
    lines += [
        f"Winnaars / verliezers:  {r['wins']} / {r['losses']}   (winstkans {r['win_rate_pct']:.0f}%)",
        f"Resultaat voor kosten:  {r['gross_sol']:+.5f} SOL",
        f"Geschatte kosten:       {-r['costs_sol']:+.5f} SOL",
        f"Resultaat na kosten:    {r['net_sol']:+.5f} SOL   "
        f"({r['net_pct_of_stack']:+.1f}% van je stapel van {CONFIG.stack_size_sol} SOL)",
        f"Gemiddelde winnaar:     {r['avg_win_sol']:+.5f} SOL",
        f"Gemiddelde verliezer:   {r['avg_loss_sol']:+.5f} SOL",
    ]
    if r["by_reason"]:
        lines.append("Verkocht door:          " + ", ".join(f"{k} {v}x" for k, v in sorted(r["by_reason"].items())))
    lines.append("")
    if r["mode"] == "paper":
        if r["meets_paper_bar"]:
            lines.append(f"Paper-drempel gehaald: {r['costed']} trades, winst na kosten. "
                         "Live gaan blijft jouw beslissing; zeg dan zelf 'go live'.")
        else:
            todo = max(0, MIN_PAPER_TRADES - r["costed"])
            why = f"nog {todo} trades nodig" if todo else "resultaat na kosten is niet positief"
            lines.append(f"Paper-drempel NIET gehaald ({why}). Niet live gaan.")
        lines.append(f"Kosten zijn schattingen: {CONFIG.token_account_rent_sol} SOL huur per token, "
                     f"{CONFIG.paper_tx_fee_sol} SOL per transactie, {CONFIG.paper_slippage_pct}% slippage per kant.")
    return "\n".join(lines)
