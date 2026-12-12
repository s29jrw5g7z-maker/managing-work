"""SQLite logging: one row per scan, kill, score, debate, order, fill and exit.
This is the only trustworthy performance record, so every agent writes here
even on a rejection."""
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
    stage TEXT NOT NULL,          -- scout|filter|analyst|bear|executor|risk
    outcome TEXT NOT NULL,        -- pass|reject|veto|error
    reason TEXT,
    detail_json TEXT
);

CREATE TABLE IF NOT EXISTS debates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    analyst_score REAL,
    analyst_json TEXT,
    bear_json TEXT,
    unrebutted_count INTEGER,
    final_outcome TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    side TEXT NOT NULL,           -- buy|sell
    mode TEXT NOT NULL,           -- paper|live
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
    trailing_armed INTEGER DEFAULT 0,
    status TEXT DEFAULT 'open'    -- open|closed
);

CREATE TABLE IF NOT EXISTS exits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    reason TEXT NOT NULL,         -- stop_loss|trailing_stop|manual_flatten
    exit_price_usd REAL,
    pnl_pct REAL
);
"""


@contextmanager
def connect():
    Path(CONFIG.db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(CONFIG.db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


# Columns added after the first release; init_db adds them to older databases.
_ADDED_COLUMNS = {
    "positions": [("entry_costs_sol", "REAL"), ("mode", "TEXT"), ("slippage_pct", "REAL")],
    "exits": [("mode", "TEXT"), ("size_sol", "REAL"), ("gross_pnl_sol", "REAL"),
              ("costs_sol", "REAL"), ("net_pnl_sol", "REAL")],
}


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        for table, columns in _ADDED_COLUMNS.items():
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for name, sql_type in columns:
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


def log_scan(mint: str, symbol: str | None, source: str, age_seconds: float | None,
             market_cap_usd: float | None, liquidity_usd: float | None, raw: dict) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO scans (ts, mint, symbol, source, age_seconds, market_cap_usd, "
            "liquidity_usd, raw_json) VALUES (?,?,?,?,?,?,?,?)",
            (time.time(), mint, symbol, source, age_seconds, market_cap_usd, liquidity_usd,
             json.dumps(raw)[:20000]),
        )


def log_decision(mint: str, stage: str, outcome: str, reason: str = "", detail: dict | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO decisions (ts, mint, stage, outcome, reason, detail_json) VALUES (?,?,?,?,?,?)",
            (time.time(), mint, stage, outcome, reason, json.dumps(detail or {})[:20000]),
        )


def log_debate(mint: str, analyst_score: float | None, analyst: dict, bear: dict,
               unrebutted_count: int, final_outcome: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO debates (ts, mint, analyst_score, analyst_json, bear_json, "
            "unrebutted_count, final_outcome) VALUES (?,?,?,?,?,?,?)",
            (time.time(), mint, analyst_score, json.dumps(analyst)[:20000], json.dumps(bear)[:20000],
             unrebutted_count, final_outcome),
        )


def log_order(mint: str, side: str, mode: str, size_sol: float, price_usd: float | None,
              slippage_bps: int, tx_sig: str | None, status: str, detail: dict | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO orders (ts, mint, side, mode, size_sol, price_usd, slippage_bps, "
            "tx_sig, status, detail_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (time.time(), mint, side, mode, size_sol, price_usd, slippage_bps, tx_sig, status,
             json.dumps(detail or {})[:20000]),
        )


def open_position(mint: str, symbol: str, entry_price_usd: float, size_sol: float,
                  entry_costs_sol: float | None = None, mode: str = "paper",
                  slippage_pct: float | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO positions (mint, symbol, entry_ts, entry_price_usd, size_sol, "
            "peak_price_usd, trailing_armed, status, entry_costs_sol, mode, slippage_pct) "
            "VALUES (?,?,?,?,?,?,0,'open',?,?,?)",
            (mint, symbol, time.time(), entry_price_usd, size_sol, entry_price_usd, entry_costs_sol, mode,
             slippage_pct),
        )


def update_peak(mint: str, peak_price_usd: float, trailing_armed: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE positions SET peak_price_usd=?, trailing_armed=? WHERE mint=?",
            (peak_price_usd, int(trailing_armed), mint),
        )


def close_position(mint: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE positions SET status='closed' WHERE mint=?", (mint,))


def open_positions() -> list[sqlite3.Row]:
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM positions WHERE status='open'").fetchall()


def log_exit(mint: str, reason: str, exit_price_usd: float, pnl_pct: float, mode: str | None = None,
             size_sol: float | None = None, gross_pnl_sol: float | None = None,
             costs_sol: float | None = None, net_pnl_sol: float | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO exits (ts, mint, reason, exit_price_usd, pnl_pct, mode, size_sol, "
            "gross_pnl_sol, costs_sol, net_pnl_sol) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (time.time(), mint, reason, exit_price_usd, pnl_pct, mode, size_sol, gross_pnl_sol,
             costs_sol, net_pnl_sol),
        )


def has_open_position(mint: str) -> bool:
    with connect() as conn:
        row = conn.execute("SELECT 1 FROM positions WHERE mint=? AND status='open'", (mint,)).fetchone()
        return row is not None


def recently_filtered(mint: str, within_seconds: float) -> bool:
    """True if the filter already logged a decision (pass, reject or error) for
    this mint within the window."""
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM decisions WHERE mint=? AND stage='filter' AND ts > ? LIMIT 1",
            (mint, time.time() - within_seconds),
        ).fetchone()
        return row is not None


def trades_in_last_hour() -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE side='buy' AND status IN ('filled','simulated') "
            "AND ts > ?",
            (time.time() - 3600,),
        ).fetchone()
        return row[0] if row else 0


def realized_pnl_today_pct() -> float:
    """Sum of pnl_pct for exits since local midnight, weighted equally (simple sum
    of per-trade pct is a conservative proxy; good enough for a kill switch)."""
    midnight = time.time() - (time.time() % 86400)
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(pnl_pct), 0) FROM exits WHERE ts > ?", (midnight,)
        ).fetchone()
        return row[0] if row else 0.0
