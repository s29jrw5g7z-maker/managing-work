"""Measure the dashboard's /api/state build on a synthetic database.

Offline only: builds a fake SQLite file under /tmp (refuses any other path),
fills it with three busy days of rows, then times `dashboard.cached_state()`
with the cache defeated, counts SQL statements and reports the payload size.
Never touches a real database, wallet or network.

    DB_PATH=/tmp/coredesk-bench/bench.db python tools/bench_dashboard.py [--runs 30]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

AGENTS = ["FEED", "RANK", "SURGE", "ALPHA", "COPY", "HOLD", "WHALE", "DEV"]


def seed(path: Path, days: int = 3) -> None:
    from desk import db
    rnd = random.Random(7)
    db.init_db()
    now = time.time()
    t0 = now - days * 86400
    mints = [f"Mint{i:05d}pump" for i in range(6000)]
    con = sqlite3.connect(path)
    with con:
        con.executemany("INSERT INTO scans (ts, mint, symbol, source, liquidity_usd, raw_json) VALUES (?,?,?,?,?,?)",
                        [(t0 + rnd.random() * days * 86400, rnd.choice(mints), "SYM", "gecko", 50000, "{}")
                         for _ in range(20000 * days)])
        con.executemany("INSERT INTO decisions (ts, mint, stage, outcome, reason, detail_json) VALUES (?,?,?,?,?,?)",
                        [(t0 + rnd.random() * days * 86400, rnd.choice(mints), rnd.choice(["guard", "core", "executor"]),
                          rnd.choice(["pass", "reject", "reject", "error"]), "min_liquidity", "{}")
                         for _ in range(15000 * days)])
        con.executemany("INSERT INTO votes (ts, mint, symbol, agent, vote, note) VALUES (?,?,?,?,?,?)",
                        [(t0 + rnd.random() * days * 86400, rnd.choice(mints), "SYM", a,
                          rnd.choice(["yes", "abstain", "abstain", "no"]), "note") for _ in range(1500 * days) for a in AGENTS])
        steps = json.dumps({"steps": ["Gevonden", "Afgewezen: min_liquidity: liquidity $25921.27"], "votes": [],
                            "mcap": 225435})
        voted = json.dumps({"steps": ["Gevonden", "Guard ok"], "mcap": 99000,
                            "votes": [{"agent": a, "vote": "abstain", "note": "x"} for a in AGENTS]})
        ev = []
        for _ in range(days * 3000):
            ev.append((t0 + rnd.random() * days * 86400, "card", "M", "SYM", "afgewezen", steps))
        for _ in range(days * 300):
            ev.append((t0 + rnd.random() * days * 86400, "card", "M", "SYM", "geen koop", voted))
        for kind, n in (("found", 8000), ("copy", 6000), ("checking", 3000), ("info", 500), ("kill", 50),
                        ("buy", 40), ("sell", 40)):
            ev += [(t0 + rnd.random() * days * 86400, kind, "M", "SYM", f"{kind} tekst", "{}") for _ in range(n * days)]
        ev.sort()
        con.executemany("INSERT INTO events (ts, kind, mint, symbol, text, data_json) VALUES (?,?,?,?,?,?)", ev)
        con.executemany("INSERT INTO shadow (ts, mint, symbol, reason, price_usd, resolved_ts, price_later_usd, change_pct) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        [(t0 + rnd.random() * days * 86400, rnd.choice(mints), "SYM", "min_liquidity", 1.0, now, 1.1,
                          rnd.uniform(-90, 200)) for _ in range(2000 * days)])
        ex = []
        for i in range(60 * days):
            ts = t0 + rnd.random() * days * 86400
            pnl = rnd.uniform(-35, 80)
            ex.append((ts, mints[i], f"S{i}", rnd.choice(["stop_loss", "trailing_stop", "HARD_SL"]), 1.0, pnl,
                       rnd.choice(["live", "pump"]), 0.14, 0.14 * pnl / 100, None, 0.14 * pnl / 100,
                       rnd.choice(["bot", "kopie", "sniper"])))
        con.executemany("INSERT INTO exits (ts, mint, symbol, reason, exit_price_usd, pnl_pct, mode, size_sol, "
                        "gross_pnl_sol, costs_sol, net_pnl_sol, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", ex)
        con.executemany("INSERT INTO positions (mint, symbol, entry_ts, entry_price_usd, size_sol, peak_price_usd, "
                        "last_price_usd, status, mode, agree) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        [(mints[i], f"S{i}", t0 + i * 600, 1.0, 0.14, 1.2, 1.05, "closed", "live", 4) for i in range(180)]
                        + [("OpenA", "OPA", now - 300, 1.0, 0.11, 1.1, 1.04, "open", "live", 0),
                           ("OpenB", "OPB", now - 60, 1.0, 0.09, 1.0, 0.95, "open", "pump", None)])
    con.close()


def measure(runs: int) -> dict:
    from desk import dashboard
    count = {"n": 0}
    real_connect = sqlite3.connect

    def counting_connect(*a, **kw):
        c = real_connect(*a, **kw)
        c.set_trace_callback(lambda _s: count.__setitem__("n", count["n"] + 1))
        return c

    sqlite3.connect = counting_connect
    try:
        times, size, statements = [], 0, 0
        for i in range(runs):
            dashboard._state_cache["at"] = 0.0     # defeat the 1.5 s cache: measure a real build
            count["n"] = 0
            t = time.perf_counter()
            body = dashboard.cached_state()
            times.append((time.perf_counter() - t) * 1000)
            size, statements = len(body), count["n"]
    finally:
        sqlite3.connect = real_connect
    times.sort()
    return {"runs": runs, "p50_ms": round(statistics.median(times), 1),
            "p95_ms": round(times[max(0, int(len(times) * 0.95) - 1)], 1),
            "payload_kb": round(size / 1024, 1), "sql_statements": statements}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--reseed", action="store_true")
    a = ap.parse_args()
    path = Path(os.environ.get("DB_PATH", ""))
    if not str(path).startswith(("/tmp/", "/var/tmp/")):
        raise SystemExit("DB_PATH must be a file under /tmp/ (never a real database)")
    if a.reseed and path.exists():
        path.unlink()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        seed(path)
    print(json.dumps(measure(a.runs)))


if __name__ == "__main__":
    main()
