"""Agent tooling: fills an EMPTY throwaway database with demo data so every
dashboard section has something to render (trades, open positions, agent
votes, coin cards, feed) without network or keys. Never point it at a real
database: it refuses when the file already exists.
Run from coredesk/ with DB_PATH set:  DB_PATH=/tmp/x/demo.db python <this file>"""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from desk import agents, db  # noqa: E402

path = os.environ.get("DB_PATH", "")
if not path.startswith(("/tmp/", "/var/tmp/")) or os.path.exists(path):
    sys.exit("seed_demo: set DB_PATH to a NEW file under /tmp (refusing to touch an existing database)")
db.init_db()
now = time.time()
trades = [("DEMOA", -6.4, "stop_loss"), ("DEMOB", 18.2, "trailing_stop"), ("DEMOC", 9.1, "trailing_stop"),
          ("DEMOD", -6.1, "stop_loss"), ("DEMOE", 31.0, "trailing_stop")]
with db.connect() as conn:
    for i, (sym, pnl, reason) in enumerate(trades):
        gross = 0.08 * pnl / 100
        costs = 0.0029
        conn.execute("INSERT INTO exits (ts, mint, symbol, reason, exit_price_usd, pnl_pct, mode, size_sol, "
                     "gross_pnl_sol, costs_sol, net_pnl_sol) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (now - 3600 * (5 - i), f"M{sym}", sym, reason, 1.0, pnl, "paper", 0.08, gross, costs,
                      gross - costs))
        conn.execute("INSERT INTO scans (ts, mint, symbol, source, raw_json) VALUES (?,?,?,?,?)",
                     (now - 3600 * (6 - i), f"M{sym}", sym, "demo", "{}"))
        conn.execute("INSERT INTO events (ts, kind, mint, symbol, text, data_json) VALUES (?,?,?,?,?,?)",
                     (now - 3600 * (5 - i), "sell", f"M{sym}", sym,
                      f"Verkocht ${sym} {gross - costs:+.4f} SOL", "{}"))
db.open_position("MDEMOF", "DEMOF", 1.0, 0.08, entry_costs_sol=0.0029, mode="paper", slippage_pct=1.0, agree=5)
db.update_position("MDEMOF", 1.15, 1.09, True)
votes = [{"agent": a, "vote": v, "note": n} for a, v, n in [
    ("FEED", "yes", "3.2u oud, 410 kopen / 290 verkopen"), ("RANK", "yes", "trending #4"),
    ("SURGE", "yes", "vol 2.6x / 5m"), ("ALPHA", "yes", "31 kopers, top-3 22% van kopen (100 swaps)"),
    ("COPY", "abstain", "geen wallets in config/copy_wallets.txt"), ("HOLD", "yes", "top10 12%, grootste 2.1%"),
    ("WHALE", "abstain", "1 grote kopers 6.2 SOL, 0 grote verkopers 0.0 SOL"), ("DEV", "yes", "dev 0.0%, bundles 1.4%")]]
assert [v["agent"] for v in votes] == agents.AGENTS
db.log_votes("MDEMOF", "DEMOF", votes)
db.log_event("card", "bought", "MDEMOF", "DEMOF", {
    "steps": ["Gevonden", "Markt ok: liq $88,000, 5400 trades/24u", "Mint en freeze uit",
              "Rug check: dev 0.0%, bundles 1.4%, top-10 12%, LP 100% lock", "Verkoopbaar: heen en terug 1.8% kosten",
              "Agents: 5/8 ja", "Claude niet gekoppeld", "Gekocht 0.0800 SOL (papier)"],
    "votes": votes, "mcap": 640000})
db.log_event("buy", "Gekocht $DEMOF: 5/8 agents eens", "MDEMOF", "DEMOF")
print("seeded", path)
