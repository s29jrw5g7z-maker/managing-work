"""Paper test of other vote rules (2026-12-10, user: "Ja + analyseren en alles
totaalplaatje"). For every vote round the eight agents held, it asks: would
another rule have bought this coin, and how did the coin do afterwards?

Outcome of a round: the desk's own exit result when it bought the coin,
otherwise the price change about two hours later (the shadow measurement; a
coin that vanished counts as -100%). The two are not the same measure (an exit
has a stop, the shadow price does not), so small samples say little.

Information only. Nothing here changes a vote, a filter, the core rule or a
trade; a failure here never touches trading."""
from __future__ import annotations

import logging
import time

from .config import CONFIG

logger = logging.getLogger("desk.votetest")
ROUND_SECONDS = 60          # votes on one coin within a minute are one round
MATCH_SECONDS = 600         # same window the learn scorecard uses
EXIT_WITHIN_SECONDS = 86400
STRONG = ("ALPHA", "WHALE", "RANK")   # the agents the user asked to weigh heavier
GONE_PCT = -100.0


def _rules() -> list[tuple[str, callable]]:
    need = CONFIG.min_agree

    def now(r):
        return r["no"] == 0 and r["yes"] >= need

    def heavier(r):  # a yes from ALPHA, WHALE or RANK counts twice
        return r["no"] == 0 and r["yes"] + r["strong_yes"] >= need

    def alpha_must(r):
        return now(r) and r["votes"].get("ALPHA") == "yes"

    def two_strong(r):
        return r["no"] == 0 and r["strong_yes"] >= 2

    return [("nu: 0 nee, min. %d ja" % need, now),
            ("ALPHA/WHALE/RANK tellen dubbel", heavier),
            ("nu + ALPHA moet ja zeggen", alpha_must),
            ("2 van ALPHA/WHALE/RANK ja, 0 nee", two_strong)]


def rounds(votes: list[dict]) -> list[dict]:
    """votes: {agent, vote, mint, ts}, any order -> one dict per vote round."""
    out: list[dict] = []
    last: dict[str, dict] = {}
    for v in sorted(votes, key=lambda x: x["ts"]):
        r = last.get(v["mint"])
        if r is None or v["ts"] - r["ts"] > ROUND_SECONDS:
            r = {"mint": v["mint"], "ts": v["ts"], "votes": {}}
            last[v["mint"]] = r
            out.append(r)
        r["votes"][v["agent"]] = v["vote"]
    for r in out:
        vs = r["votes"]
        r["yes"] = sum(1 for x in vs.values() if x == "yes")
        r["no"] = sum(1 for x in vs.values() if x == "no")
        r["strong_yes"] = sum(1 for a in STRONG if vs.get(a) == "yes")
    return out


def attach_outcomes(rs: list[dict], shadows: list[dict], exits: list[dict]) -> list[dict]:
    """shadows: resolved {mint, ts, change_pct}; exits: {mint, ts, pnl_pct}.
    Keeps only rounds with a known outcome."""
    sh: dict[str, list] = {}
    for s in shadows:
        sh.setdefault(s["mint"], []).append(s)
    ex: dict[str, list] = {}
    for e in exits:
        ex.setdefault(e["mint"], []).append(e)
    done = []
    for r in rs:
        e = next((e for e in sorted(ex.get(r["mint"], ()), key=lambda x: x["ts"])
                  if r["ts"] <= e["ts"] <= r["ts"] + EXIT_WITHIN_SECONDS and e["pnl_pct"] is not None), None)
        if e is not None:
            done.append({**r, "outcome": e["pnl_pct"], "source": "exit"})
            continue
        s = next((s for s in sh.get(r["mint"], ()) if s["ts"] - MATCH_SECONDS <= r["ts"] <= s["ts"] + 5), None)
        if s is not None:
            change = s["change_pct"]
            done.append({**r, "outcome": GONE_PCT if change is None else change, "source": "shadow"})
    return done


def compare(done: list[dict]) -> list[dict]:
    """Per rule: how many rounds it would have bought, how many of those went
    up, the average outcome, and how many >=+50% winners it would have skipped."""
    out = []
    for name, rule in _rules():
        picked = [r["outcome"] for r in done if rule(r)]
        skipped_winners = sum(1 for r in done if not rule(r) and r["outcome"] >= 50)
        n = len(picked)
        out.append({"rule": name, "buys": n,
                    "up_pct": round(100 * sum(1 for x in picked if x > 0) / n) if n else None,
                    "avg_pct": round(sum(picked) / n, 1) if n else None,
                    "missed_50": skipped_winners})
    return out


def from_db(conn, days: float = 7) -> dict:
    import sqlite3
    conn.row_factory = sqlite3.Row
    since = time.time() - days * 86400

    def rows(sql, params):
        try:
            return [dict(x) for x in conn.execute(sql, params).fetchall()]
        except Exception:  # noqa: BLE001  read-only report
            return []
    votes = rows("SELECT agent, vote, mint, ts FROM votes WHERE ts>?", (since,))
    shadows = rows("SELECT mint, ts, change_pct FROM shadow WHERE ts>? AND resolved_ts IS NOT NULL", (since,))
    exits = rows("SELECT mint, ts, pnl_pct FROM exits WHERE ts>?", (since,))
    done = attach_outcomes(rounds(votes), shadows, exits)
    return {"rounds": len(done), "rules": compare(done)}


def log_line(result: dict) -> str:
    parts = [f"{r['rule']}: {r['buys']} buys, {r['up_pct'] if r['up_pct'] is not None else '-'}% omhoog, "
             f"gem {r['avg_pct'] if r['avg_pct'] is not None else '-'}%, {r['missed_50']} winnaars gemist"
             for r in result["rules"]]
    return f"VOTETEST {result['rounds']} rondes | " + " | ".join(parts)
