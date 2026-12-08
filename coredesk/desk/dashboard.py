"""Phone-first dashboard in the style of the videos: balance and multiplier,
equity curve, ticker, eight agent cards with live load, the "8 agents ->
core -> execute" network, the coin being checked with its steps, the done
list, a connections sheet and the night recap.

Standard library only. Read-only over the database. Token names come from
untrusted on-chain data and are only ever inserted with textContent. No key
or RPC URL is ever sent to the page, only whether something is linked.
Binds to 127.0.0.1 unless DASHBOARD_HOST says otherwise."""
from __future__ import annotations

import hmac
import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import agents, db, loop, report
from .config import CONFIG

PUBLIC_RPC_HOSTS = {"api.mainnet-beta.solana.com"}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
COOKIE = "desk_key"
MIN_TOKEN_LEN = 16


def bind_problem(cfg=None) -> str | None:
    """Why the dashboard must not start with this config, or None."""
    cfg = cfg or CONFIG
    if cfg.dashboard_host in LOOPBACK:
        return None
    if not cfg.dashboard_token or len(cfg.dashboard_token) < MIN_TOKEN_LEN:
        return (f"DASHBOARD_HOST={cfg.dashboard_host} maakt het dashboard bereikbaar van buitenaf. "
                f"Zet eerst DASHBOARD_TOKEN (minstens {MIN_TOKEN_LEN} tekens) in .env.")
    return None


def connections() -> list[dict]:
    rpc_host = urlparse(CONFIG.solana_rpc_url).hostname or ""
    copy_n = len(agents.load_copy_wallets())
    return [
        {"name": "Eigen Solana RPC (bv. Helius)", "ok": rpc_host not in PUBLIC_RPC_HOSTS,
         "note": "nodig: publieke RPC geeft 429 op holder-checks" if rpc_host in PUBLIC_RPC_HOSTS else "gekoppeld"},
        {"name": "Anthropic API key (Claude veto)", "ok": bool(CONFIG.anthropic_api_key),
         "note": "optioneel: Claude mag alleen blokkeren"},
        {"name": "Jupiter API key", "ok": bool(CONFIG.jupiter_api_key), "note": "nodig voor live, sneller quoten"},
        {"name": "Burner wallet (SOLANA_PRIVATE_KEY)", "ok": bool(CONFIG.solana_private_key),
         "note": "alleen voor live, nooit in chat"},
        {"name": "Copy-wallets (COPY)", "ok": copy_n > 0, "note": f"{copy_n} wallets in config/copy_wallets.txt"},
        {"name": "GMGN/Birdeye (ALPHA, WHALE)", "ok": False, "note": "nog niet gebouwd; die 2 agents onthouden zich"},
        {"name": "PumpPortal, GeckoTerminal, DexScreener, RugCheck", "ok": True, "note": "gratis, geen key"},
        {"name": "Dashboard-wachtwoord (DASHBOARD_TOKEN)", "ok": bool(CONFIG.dashboard_token),
         "note": "nodig als je dit op je telefoon via een VPS opent"},
    ]


def _rows(conn, sql, params=()):
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.OperationalError:
        return []


def _data(row: dict) -> dict:
    try:
        return json.loads(row.get("data_json") or "{}")
    except json.JSONDecodeError:
        return {}


def build_state() -> dict:
    if not Path(CONFIG.db_path).exists():
        db.init_db()
    conn = sqlite3.connect(f"file:{CONFIG.db_path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        exits = _rows(conn, "SELECT ts, symbol, reason, pnl_pct, gross_pnl_sol, net_pnl_sol, mode FROM exits "
                            "ORDER BY ts")
        open_pos = _rows(conn, "SELECT mint, symbol, entry_ts, entry_price_usd, last_price_usd, size_sol, agree, "
                               "trailing_armed FROM positions WHERE status='open' ORDER BY entry_ts DESC")
        events = _rows(conn, "SELECT ts, kind, symbol, text, data_json FROM events ORDER BY id DESC LIMIT 40")
        cards = _rows(conn, "SELECT ts, symbol, text, data_json FROM events WHERE kind='card' ORDER BY id DESC "
                            "LIMIT 9")
        checking = _rows(conn, "SELECT ts, symbol, data_json FROM events WHERE kind='checking' ORDER BY id DESC "
                               "LIMIT 1")
        recent_votes = _rows(conn, "SELECT agent, vote, note, symbol FROM votes ORDER BY id DESC LIMIT 400")
        hour_votes = _rows(conn, "SELECT agent, COUNT(*) AS n, SUM(vote='yes') AS yes FROM votes WHERE ts>? "
                                 "GROUP BY agent", (time.time() - 3600,))
        total_yes = _rows(conn, "SELECT COUNT(*) AS n FROM votes WHERE vote='yes'")
        scanned = _rows(conn, "SELECT COUNT(DISTINCT mint) AS n FROM scans")
    finally:
        conn.close()

    stack = CONFIG.stack_size_sol
    bal, curve = stack, [stack]
    for e in exits:
        bal += e["net_pnl_sol"] if e["net_pnl_sol"] is not None else (e["gross_pnl_sol"] or 0.0)
        curve.append(bal)
    wins = sum(1 for e in exits if (e["net_pnl_sol"] if e["net_pnl_sol"] is not None else e["gross_pnl_sol"] or 0) > 0)

    per_agent = {a: [] for a in agents.AGENTS}
    for v in recent_votes:
        if v["agent"] in per_agent and len(per_agent[v["agent"]]) < 50:
            per_agent[v["agent"]].append(v)
    hour = {h["agent"]: h for h in hour_votes}
    agent_cards = []
    for a in agents.AGENTS:
        vs = per_agent[a]
        active = sum(1 for v in vs if v["vote"] != "abstain")
        agent_cards.append({
            "agent": a, "role": agents.ROLES[a],
            "last_vote": vs[0]["vote"] if vs else None,
            "last_note": (f"${vs[0]['symbol']} " if vs and vs[0]["symbol"] else "") + (vs[0]["note"] if vs else "wacht"),
            "load": round(100 * active / len(vs)) if vs else 0,
            "hour_checked": (hour.get(a) or {}).get("n", 0), "hour_yes": (hour.get(a) or {}).get("yes", 0) or 0,
        })

    def card(row):
        d = _data(row)
        return {"symbol": row["symbol"], "ts": row["ts"], "result": row["text"], "steps": d.get("steps", []),
                "votes": d.get("votes", []), "mcap": d.get("mcap")}

    now_checking = None
    if checking and (not cards or checking[0]["ts"] > cards[0]["ts"]):
        now_checking = {"symbol": checking[0]["symbol"], "ts": checking[0]["ts"], "mcap": _data(checking[0]).get("mcap")}

    r = report.build("live" if CONFIG.live_trading else "paper")
    return {
        "now": time.time(),
        "mode": "live" if CONFIG.live_trading else "paper",
        "stack": stack, "balance": bal, "multiple": bal / stack if stack else 1.0,
        "wins": wins, "losses": len(exits) - wins, "trades": len(exits), "curve": curve,
        "scanned": scanned[0]["n"] if scanned else 0, "signals": total_yes[0]["n"] if total_yes else 0,
        "open": [{"symbol": p["symbol"], "size_sol": p["size_sol"], "agree": p["agree"],
                  "pnl_pct": ((p["last_price_usd"] or 0) / p["entry_price_usd"] - 1) * 100 if p["entry_price_usd"] else 0,
                  "trailing": bool(p["trailing_armed"])} for p in open_pos],
        "exits": [{"symbol": e["symbol"], "ts": e["ts"], "reason": e["reason"], "pnl_pct": e["pnl_pct"],
                   "sol": e["net_pnl_sol"] if e["net_pnl_sol"] is not None else e["gross_pnl_sol"]}
                  for e in reversed(exits[-25:])],
        "ticker": [{"kind": e["kind"], "symbol": e["symbol"], "text": e["text"]}
                   for e in events if e["kind"] in ("buy", "sell")][:10],
        "feed": [{"ts": e["ts"], "kind": e["kind"], "text": e["text"]} for e in events if e["kind"] not in ("card", "checking")][:20],
        "agents": agent_cards, "min_agree": CONFIG.min_agree,
        "checking": now_checking, "latest": card(cards[0]) if cards else None,
        "done": [card(c) for c in cards[1:9]],
        "kill": loop.kill_switch(),
        "connections": connections(),
        "recap": {k: r[k] for k in ("start_sol", "end_sol", "multiple", "scanned", "passed_guard", "closed", "wins",
                                    "losses", "net_sol", "costs_sol", "meets_paper_bar")}
                 | {"best": (r["best"] or {}).get("symbol"), "best_sol": (r["best"] or {}).get("net_pnl_sol"),
                    "worst": (r["worst"] or {}).get("symbol"), "worst_sol": (r["worst"] or {}).get("net_pnl_sol")},
        "rules": {"size_pct": CONFIG.position_size_pct, "stop": CONFIG.stop_loss_pct,
                  "trail_after": CONFIG.trailing_trigger_pct, "trail": CONFIG.trailing_stop_pct,
                  "max_open": CONFIG.max_open_positions, "max_hour": CONFIG.max_trades_per_hour,
                  "daily": CONFIG.daily_loss_limit_pct},
    }


PAGE = (Path(__file__).parent / "dashboard.html")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self, query: dict) -> bool:
        token = CONFIG.dashboard_token
        if not token:
            return True
        given = (query.get("key") or [""])[0]
        if not given:
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE:
                    given = value
        return hmac.compare_digest(given.encode(), token.encode())

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        if not self._authorized(query):
            self._send(401, "Geen toegang. Open de link met ?key=<je DASHBOARD_TOKEN>.".encode(),
                       "text/plain; charset=utf-8")
            return
        if "key" in query:  # remember it in a cookie and drop it from the address bar
            self.send_response(303)
            self.send_header("Set-Cookie", f"{COOKIE}={query['key'][0]}; HttpOnly; SameSite=Strict; Path=/; "
                                           "Max-Age=2592000")
            self.send_header("Location", path or "/")
            self.end_headers()
            return
        if path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            try:
                body = json.dumps(build_state(), default=str).encode()
                self._send(200, body, "application/json")
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": type(exc).__name__}).encode(), "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *args):  # quiet
        pass


def serve() -> None:
    problem = bind_problem()
    if problem:
        raise SystemExit(problem)
    db.init_db()
    server = ThreadingHTTPServer((CONFIG.dashboard_host, CONFIG.dashboard_port), Handler)
    print(f"dashboard on http://{CONFIG.dashboard_host}:{CONFIG.dashboard_port}")
    server.serve_forever()
