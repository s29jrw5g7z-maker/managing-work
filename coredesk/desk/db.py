"""SQLite record of everything the desk does: scans, guard decisions, agent
votes, orders, positions, exits and a short event feed for the dashboard.
This is the only trustworthy performance record, so every step writes here,
rejections included."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .config import CONFIG

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    source TEXT,
    age_seconds REAL,
    market_cap_usd REAL,
    liquidity_usd REAL,
    raw_json TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    stage TEXT NOT NULL,          -- guard|core|claude|executor|risk|loop
    outcome TEXT NOT NULL,        -- pass|reject|veto|error
    reason TEXT,
    detail_json TEXT
);
CREATE TABLE IF NOT EXISTS votes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    agent TEXT NOT NULL,          -- FEED|RANK|SURGE|ALPHA|COPY|HOLD|WHALE|DEV
    vote TEXT NOT NULL,           -- yes|no|abstain
    note TEXT
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    side TEXT NOT NULL,
    mode TEXT NOT NULL,
    size_sol REAL,
    price_usd REAL,
    slippage_bps INTEGER,
    tx_sig TEXT,
    status TEXT,
    detail_json TEXT
);
CREATE TABLE IF NOT EXISTS positions (
    mint TEXT PRIMARY KEY,
    symbol TEXT,
    entry_ts REAL,
    entry_price_usd REAL,
    size_sol REAL,
    peak_price_usd REAL,
    last_price_usd REAL,
    trailing_armed INTEGER DEFAULT 0,
    status TEXT DEFAULT 'open',
    entry_costs_sol REAL,
    mode TEXT,
    slippage_pct REAL,
    agree INTEGER
);
CREATE TABLE IF NOT EXISTS exits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    reason TEXT NOT NULL,
    exit_price_usd REAL,
    pnl_pct REAL,
    mode TEXT,
    size_sol REAL,
    gross_pnl_sol REAL,
    costs_sol REAL,
    net_pnl_sol REAL
);
CREATE TABLE IF NOT EXISTS shadow (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    reason TEXT NOT NULL,         -- guard rule code or core reason of the rejection
    price_usd REAL,               -- price when it was rejected
    resolved_ts REAL,             -- when the later price was read (or given up)
    price_later_usd REAL,
    change_pct REAL               -- NULL when resolved without a price (coin gone)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,           -- found|checking|reject|vote|buy|sell|info|kill
    mint TEXT,
    symbol TEXT,
    text TEXT,
    data_json TEXT
);
"""


@contextmanager
def connect():
    Path(CONFIG.db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(CONFIG.db_path, timeout=10)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


# Indexes for the dashboard's per-refresh reads (2026-12-09: no index at all, so every
# refresh scanned whole tables; on three synthetic busy days that cost about 90 ms of SQL).
INDEXES = """
CREATE INDEX IF NOT EXISTS ix_events_kind_ts ON events(kind, ts);
CREATE INDEX IF NOT EXISTS ix_votes_ts ON votes(ts);
CREATE INDEX IF NOT EXISTS ix_votes_mint ON votes(mint);
CREATE INDEX IF NOT EXISTS ix_scans_ts_mint ON scans(ts, mint);
CREATE INDEX IF NOT EXISTS ix_decisions_ts ON decisions(ts, stage, outcome, mint);
CREATE INDEX IF NOT EXISTS ix_decisions_stage ON decisions(stage, outcome, mint);
CREATE INDEX IF NOT EXISTS ix_shadow_ts ON shadow(ts);
CREATE INDEX IF NOT EXISTS ix_exits_ts ON exits(ts);
CREATE INDEX IF NOT EXISTS ix_orders_mint_ts ON orders(mint, ts);
"""
_initialized: set[str] = set()


def init_db() -> None:
    """Creates the tables once per process and database file. The dashboard used to run this
    (a write) on every refresh through report.build."""
    if CONFIG.db_path in _initialized and Path(CONFIG.db_path).exists():
        return
    with connect() as conn:
        conn.executescript(SCHEMA)
        try:  # added 2026-12-09: half sold at the take-profit, the rest runs
            conn.execute("ALTER TABLE positions ADD COLUMN tp1_done INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # already there
        try:  # added 2026-12-09: which part of the bot traded (bot, kopie, sniper), for the overview
            conn.execute("ALTER TABLE exits ADD COLUMN source TEXT")
        except sqlite3.OperationalError:
            pass
        conn.executescript(INDEXES)
    _initialized.add(CONFIG.db_path)


def _j(obj) -> str:
    return json.dumps(obj or {}, default=str)[:20000]


def log_scan(mint, symbol, source, age_seconds, market_cap_usd, liquidity_usd, raw: dict) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO scans (ts, mint, symbol, source, age_seconds, market_cap_usd, liquidity_usd, raw_json) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (time.time(), mint, symbol, source, age_seconds, market_cap_usd, liquidity_usd, _j(raw)))


def log_decision(mint: str, stage: str, outcome: str, reason: str = "", detail: dict | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO decisions (ts, mint, stage, outcome, reason, detail_json) VALUES (?,?,?,?,?,?)",
            (time.time(), mint, stage, outcome, reason, _j(detail)))


def log_votes(mint: str, symbol: str, votes: list[dict]) -> None:
    now = time.time()
    with connect() as conn:
        conn.executemany(
            "INSERT INTO votes (ts, mint, symbol, agent, vote, note) VALUES (?,?,?,?,?,?)",
            [(now, mint, symbol, v["agent"], v["vote"], v.get("note", "")) for v in votes])


def log_event(kind: str, text: str, mint: str | None = None, symbol: str | None = None,
              data: dict | None = None) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO events (ts, kind, mint, symbol, text, data_json) VALUES (?,?,?,?,?,?)",
                     (time.time(), kind, mint, symbol, text, _j(data)))


def log_order(mint, side, mode, size_sol, price_usd, slippage_bps, tx_sig, status, detail=None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO orders (ts, mint, side, mode, size_sol, price_usd, slippage_bps, tx_sig, status, "
            "detail_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (time.time(), mint, side, mode, size_sol, price_usd, slippage_bps, tx_sig, status, _j(detail)))


def open_position(mint, symbol, entry_price_usd, size_sol, entry_costs_sol=None, mode="paper",
                  slippage_pct=None, agree=None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO positions (mint, symbol, entry_ts, entry_price_usd, size_sol, peak_price_usd, "
            "last_price_usd, trailing_armed, status, entry_costs_sol, mode, slippage_pct, agree) "
            "VALUES (?,?,?,?,?,?,?,0,'open',?,?,?,?)",
            (mint, symbol, time.time(), entry_price_usd, size_sol, entry_price_usd, entry_price_usd,
             entry_costs_sol, mode, slippage_pct, agree))


def update_position(mint: str, peak_price_usd: float, last_price_usd: float, trailing_armed: bool) -> None:
    with connect() as conn:
        conn.execute("UPDATE positions SET peak_price_usd=?, last_price_usd=?, trailing_armed=? WHERE mint=?",
                     (peak_price_usd, last_price_usd, int(trailing_armed), mint))


def take_partial(mint: str, size_left: float, costs_left: float | None) -> None:
    """Part of the position was sold at the take-profit: keep the rest open."""
    with connect() as conn:
        conn.execute("UPDATE positions SET size_sol=?, entry_costs_sol=?, tp1_done=1 WHERE mint=?",
                     (size_left, costs_left, mint))


def close_position(mint: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE positions SET status='closed' WHERE mint=?", (mint,))


def open_positions() -> list[sqlite3.Row]:
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM positions WHERE status='open'").fetchall()


def log_exit(mint, symbol, reason, exit_price_usd, pnl_pct, mode=None, size_sol=None, gross_pnl_sol=None,
             costs_sol=None, net_pnl_sol=None, source=None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO exits (ts, mint, symbol, reason, exit_price_usd, pnl_pct, mode, size_sol, gross_pnl_sol, "
            "costs_sol, net_pnl_sol, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), mint, symbol, reason, exit_price_usd, pnl_pct, mode, size_sol, gross_pnl_sol,
             costs_sol, net_pnl_sol, source))


def last_exit(mint: str) -> tuple[float, float | None] | None:
    """(ts, pnl_pct) of the newest exit of this mint, or None."""
    with connect() as conn:
        row = conn.execute("SELECT ts, pnl_pct FROM exits WHERE mint=? ORDER BY ts DESC LIMIT 1", (mint,)).fetchone()
        return (row[0], row[1]) if row else None


def last_entry_price(mint: str) -> float | None:
    """Entry price (USD) of the newest position in this mint, open or closed."""
    with connect() as conn:
        row = conn.execute("SELECT entry_price_usd FROM positions WHERE mint=? ORDER BY entry_ts DESC LIMIT 1",
                           (mint,)).fetchone()
        return float(row[0]) if row and row[0] else None


def losing_exits_since(mint: str, since_ts: float) -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM exits WHERE mint=? AND ts>=? AND pnl_pct<0",
                            (mint, since_ts)).fetchone()[0]


def has_open_position(mint: str) -> bool:
    with connect() as conn:
        return conn.execute("SELECT 1 FROM positions WHERE mint=? AND status='open'", (mint,)).fetchone() is not None


def recently_checked(mint: str, within_seconds: float) -> bool:
    """True if the guard already decided on this mint within the window."""
    with connect() as conn:
        row = conn.execute("SELECT 1 FROM decisions WHERE mint=? AND stage='guard' AND ts > ? LIMIT 1",
                           (mint, time.time() - within_seconds)).fetchone()
        return row is not None


def last_guard_decision(mint: str) -> tuple[float, str, str] | None:
    """(ts, outcome, reason) of the newest guard decision on this mint, or None."""
    with connect() as conn:
        row = conn.execute("SELECT ts, outcome, reason FROM decisions WHERE mint=? AND stage='guard' "
                           "ORDER BY ts DESC LIMIT 1", (mint,)).fetchone()
        return (row[0], row[1], row[2] or "") if row else None


def buys_in_last_hour() -> int:
    with connect() as conn:
        row = conn.execute("SELECT COUNT(*) FROM orders WHERE side='buy' AND status IN ('filled','simulated','Success') "
                           "AND ts > ?", (time.time() - 3600,)).fetchone()
        return row[0] if row else 0


def net_pnl_today_sol() -> float:
    """Result of today's exits (UTC day) in SOL: after estimated costs for
    paper trades, before costs for live trades (their costs are on-chain)."""
    midnight = time.time() - (time.time() % 86400)
    with connect() as conn:
        row = conn.execute("SELECT COALESCE(SUM(COALESCE(net_pnl_sol, gross_pnl_sol)), 0) FROM exits WHERE ts > ?",
                           (midnight,)).fetchone()
        return row[0] if row else 0.0


def net_pnl_total_sol() -> float:
    """Realized result of all exits in SOL (same basis as net_pnl_today_sol)."""
    with connect() as conn:
        row = conn.execute("SELECT COALESCE(SUM(COALESCE(net_pnl_sol, gross_pnl_sol)), 0) FROM exits").fetchone()
        return row[0] if row else 0.0


def log_shadow(mint: str, symbol: str, reason: str, price_usd: float | None, window_s: float = 7200) -> None:
    """Remember a rejected coin's price so its later move can be measured.
    One row per mint per window."""
    if not price_usd or price_usd <= 0:
        return
    now = time.time()
    with connect() as conn:
        if conn.execute("SELECT 1 FROM shadow WHERE mint=? AND ts > ? LIMIT 1", (mint, now - window_s)).fetchone():
            return
        conn.execute("INSERT INTO shadow (ts, mint, symbol, reason, price_usd) VALUES (?,?,?,?,?)",
                     (now, mint, symbol, reason[:60], price_usd))


def shadow_due(older_than_s: float, limit: int = 60) -> list[sqlite3.Row]:
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM shadow WHERE resolved_ts IS NULL AND ts < ? ORDER BY ts LIMIT ?",
                            (time.time() - older_than_s, limit)).fetchall()


def shadow_resolve(row_id: int, price_later: float | None, change_pct: float | None) -> None:
    with connect() as conn:
        conn.execute("UPDATE shadow SET resolved_ts=?, price_later_usd=?, change_pct=? WHERE id=?",
                     (time.time(), price_later, change_pct, row_id))


def prune(scan_days: float = 3, event_days: float = 14) -> None:
    """Scans and the event feed are only for the dashboard; trades, votes
    and decisions are kept for the report."""
    now = time.time()
    with connect() as conn:
        conn.execute("DELETE FROM scans WHERE ts < ?", (now - scan_days * 86400,))
        conn.execute("DELETE FROM events WHERE ts < ?", (now - event_days * 86400,))
        conn.execute("DELETE FROM shadow WHERE ts < ?", (now - event_days * 86400,))
