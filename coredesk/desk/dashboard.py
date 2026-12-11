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
import logging
import os
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import agents, callout, claudereport, copywallets, copywatch, db, guard, helius, learn, loop, report, scout, shadow, solprice, status, tracing, votetest, wallethist, walletbal, risk
from . import ready, rpc
from .config import CONFIG, on_railway
from .infra import health

logger = logging.getLogger("desk.dashboard")

PUBLIC_RPC_HOSTS = {"api.mainnet-beta.solana.com"}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
COOKIE = "desk_key"
MIN_TOKEN_LEN = 16


def bind_problem(cfg=None) -> str | None:
    """Why the dashboard must not start with this config, or None."""
    cfg = cfg or CONFIG
    if cfg.dashboard_token and not re.fullmatch(r"[A-Za-z0-9_-]+", cfg.dashboard_token):
        return "DASHBOARD_TOKEN mag alleen letters, cijfers, - en _ bevatten."
    if cfg.dashboard_host in LOOPBACK:
        return None
    if not cfg.dashboard_token or len(cfg.dashboard_token) < MIN_TOKEN_LEN:
        return (f"DASHBOARD_HOST={cfg.dashboard_host} maakt het dashboard bereikbaar van buitenaf. "
                f"Zet eerst DASHBOARD_TOKEN (minstens {MIN_TOKEN_LEN} tekens) in .env of bij Railway onder Variables.")
    return None


def connections() -> list[dict]:
    rpc_host = urlparse(CONFIG.solana_rpc_url).hostname or ""
    copy_n = len(agents.load_copy_wallets())
    return [
        {"name": "Eigen Solana RPC (bv. Helius)", "ok": rpc_host not in PUBLIC_RPC_HOSTS,
         "note": "nodig: publieke RPC geeft 429 op holder-checks" if rpc_host in PUBLIC_RPC_HOSTS else "gekoppeld"},
        {"name": "Anthropic API key (Claude veto)", "ok": bool(CONFIG.anthropic_api_key),
         "note": "gekoppeld: Claude kijkt mee en mag alleen blokkeren" if CONFIG.anthropic_api_key
         else "optioneel: zet ANTHROPIC_API_KEY bij Railway onder Variables; Claude mag alleen blokkeren"},
        {"name": "Jupiter API key", "ok": bool(CONFIG.jupiter_api_key), "note": "nodig voor live, sneller quoten"},
        {"name": "Burner wallet (SOLANA_PRIVATE_KEY)", "ok": bool(CONFIG.solana_private_key),
         "note": "alleen voor live, nooit in chat"},
        {"name": "Copy-wallets (COPY)", "ok": copy_n > 0,
         "note": f"{copy_n} wallets gevolgd (lijst onder 'Wallets die COPY kopieert')"},
        {"name": "Helius Parsed Events (ALPHA, WHALE)", "ok": bool(helius.api_key()),
         "note": "gekoppeld via je Helius-key, 10 credits per coin" if helius.api_key()
         else "nodig: Helius-RPC-URL of HELIUS_API_KEY, anders onthouden ALPHA en WHALE zich"},
        {"name": "PumpPortal, GeckoTerminal, DexScreener, RugCheck", "ok": True, "note": "gratis, geen key"},
        {"name": "Dashboard-wachtwoord (DASHBOARD_TOKEN)", "ok": bool(CONFIG.dashboard_token),
         "note": "nodig als je dit op je telefoon opent"},
        {"name": "Transactie-melding (in dit dashboard)", "ok": True,
         "note": "grote kaart bovenaan bij elke koop en verkoop, 'Eerste transactie!' bij de eerste"},
    ] + [{"name": f"Live: {h['name']}", "ok": h["healthy"],
          "note": (f"{h['ok_n']} ok, {h['fail_n']} fouten in 10 min" + (f"; laatste: {h['last_error']}" if h["last_error"] else ""))}
         for h in health.view()] + ([{"name": "Railway-volume (opslag)", "ok": bool(os.getenv("RAILWAY_VOLUME_MOUNT_PATH")),
            "note": "gekoppeld" if os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
            else "nodig: zonder volume zijn je trades weg na elke herstart"}] if on_railway() else [])


REASON_NL = {
    "no_buy_route": "geen koop-route (Jupiter)", "no_sell_route": "niet te verkopen",
    "round_trip_loss": "kopen+verkopen kost te veel", "bundles_unknown": "bundels onbekend",
    "late_entry": "te laat: al te ver gestegen", "late_entry_unknown": "koersgrafiek onbekend",
    "rebuy_higher": "duurder dan onze vorige instap",
    "price_unknown": "geen prijs", "min_liquidity": "te weinig liquiditeit",
    "chasing_pump": "net gepompt (5 min), even wachten", "price_change_unknown": "koersverloop onbekend",
    "min_volume_h24": "te weinig volume (24u)", "min_trades_h24": "te weinig trades (24u)",
    "mcap_liquidity_ratio": "mcap/liquiditeit te scheef", "mint_authority_live": "mint niet uitgezet",
    "freeze_authority_live": "freeze niet uitgezet", "unknown_token_program": "onbekend tokenprogramma",
    "token2022_extension": "riskante Token-2022-extensie", "supply_unknown": "supply onbekend",
    "rugcheck_unavailable": "RugCheck niet bereikbaar", "rugged": "RugCheck: rugged",
    "lp_lock_unknown": "LP-lock onbekend", "lp_not_locked": "LP niet vast",
    "holders_unknown": "houders onbekend", "single_holder": "één houder te groot",
    "top10_holders": "top-10 houdt te veel", "creator_split": "verdeelde dev-wallets",
    "creator_unknown": "maker onbekend", "known_rug_deployer": "bekende rugger",
    "te_weinig_agents": "te weinig agents ja", "dev_holder_pct": "dev houdt te veel", "bundles": "gebundelde wallets", "error": "fout bij controle",
}


def reason_key(steps: list[str]) -> str | None:
    """Short Dutch label for why a checked coin was not bought, from its card steps."""
    for t in reversed(steps or []):
        if t.startswith("Afgewezen: "):
            rule = t[len("Afgewezen: "):].split(":", 1)[0].strip()
            return REASON_NL.get(rule, rule)
        if t.startswith("Geen koop: "):
            why = t[len("Geen koop: "):]
            if why.startswith("nee van "):
                return "nee van " + why[len("nee van "):].split(",")[0].strip()
            if "eens, minimaal" in why:
                return "te weinig agents ja"
            return why[:40]
        if t.startswith("Kill switch: "):
            return "kill switch"
        if t.startswith("Koop mislukt"):
            return "koop mislukt"
    return None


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


def log_row(e: dict) -> dict:
    """One line of the live log: which part of the desk acted, on what, and why.
    Plain text only; the page inserts it with textContent."""
    kind, sym = e["kind"], e.get("symbol") or ""
    tag = f"${sym} · " if sym else ""
    if kind == "copy":
        return {"ts": e["ts"], "who": "COPY", "tone": "good", "title": e.get("text") or "", "sub": "gevolgde wallet kocht"}
    if kind == "card":
        try:
            data = json.loads(e.get("data_json") or "{}")
        except ValueError:
            data = {}
        steps = data.get("steps") or []
        last = steps[-1] if steps else ""
        votes = data.get("votes") or []
        yes = sum(1 for v in votes if v.get("vote") == "yes")
        result = e.get("text") or ""
        if result == "reject":
            return {"ts": e["ts"], "who": "GUARD", "tone": "bad", "title": tag + "afgewezen",
                    "sub": reason_key([last]) or last}
        if result == "pass_no_buy":
            return {"ts": e["ts"], "who": "CORE", "tone": "mid", "title": f"{tag}{yes}/{len(votes)} agents ja",
                    "sub": "geen koop: " + (reason_key([last]) or last)}
        if result == "bought":
            return {"ts": e["ts"], "who": "EXECUTE", "tone": "good", "title": tag + "gekocht", "sub": last}
        return {"ts": e["ts"], "who": "CORE", "tone": "mid", "title": tag + result, "sub": last}
    who = {"buy": "EXECUTE", "sell": "RISK", "found": "SCOUT", "kill": "KILL"}.get(kind, kind.upper())
    tone = {"buy": "good", "sell": "mid", "found": "info", "kill": "bad"}.get(kind, "info")
    return {"ts": e["ts"], "who": who, "tone": tone, "title": e.get("text") or "", "sub": ""}


def today_summary(exits: list, now: float | None = None) -> dict:
    """Result of the trades closed since midnight, Amsterdam time."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Amsterdam")
    now_dt = datetime.fromtimestamp(time.time() if now is None else now, tz)
    start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    day = [e for e in exits if e["ts"] >= start]
    pnl = [(e["net_pnl_sol"] if e["net_pnl_sol"] is not None else (e["gross_pnl_sol"] or 0.0)) for e in day]
    best = max(day, key=lambda e: e["pnl_pct"] or 0, default=None)
    return {"trades": len(day), "pnl_sol": round(sum(pnl), 6), "wins": sum(1 for p in pnl if p > 0),
            "losses": sum(1 for p in pnl if p <= 0),
            "best": {"symbol": best["symbol"], "pnl_pct": best["pnl_pct"]} if best and (best["pnl_pct"] or 0) > 0 else None}


def performance(exits: list, stack: float) -> dict:
    """Win rate, profit factor, peak and drop from the peak over every closed trade
    (the bot's own bookkeeping after estimated costs). Read-only figures for the dashboard;
    no trading rule uses them."""
    pnl = [(e["net_pnl_sol"] if e["net_pnl_sol"] is not None else (e["gross_pnl_sol"] or 0.0)) for e in exits]
    won = sum(p for p in pnl if p > 0)
    lost = -sum(p for p in pnl if p <= 0)
    bal = peak = stack
    for p in pnl:
        bal += p
        peak = max(peak, bal)
    return {"win_rate": round(100 * sum(1 for p in pnl if p > 0) / len(pnl)) if pnl else None,
            "profit_factor": round(won / lost, 2) if lost > 0 else None,
            "won_sol": round(won, 6), "lost_sol": round(lost, 6),
            "peak_sol": round(peak, 6),
            "drawdown_pct": round((peak - bal) / peak * 100, 1) if peak > 0 else 0.0}


STATE_TTL = 1.5                 # several open tabs share one build (it reads the whole day from SQLite)
_state_lock = threading.Lock()
_state_cache: dict = {"at": 0.0, "body": b""}


def cached_state() -> bytes:
    with _state_lock:
        if time.monotonic() - _state_cache["at"] >= STATE_TTL or not _state_cache["body"]:
            _state_cache["body"] = json.dumps(build_state(), default=str).encode()
            _state_cache["at"] = time.monotonic()
        return _state_cache["body"]


SNIPER_REJECT_NL = {"slot0_bundle": "bundel bij lancering", "dev_allocation": "dev kocht te veel",
                    "dev_dump": "dev verkocht", "low_buyers": "te weinig kopers", "low_velocity": "koopdruk zakt",
                    "out_of_sol_range": "te weinig of te veel SOL", "low_ratio": "te veel verkopen",
                    "unsupported_mode": "onbekend lanceertype"}


def exit_source(row) -> str:
    """bot, kopie or sniper. Exits before 2026-12-09 18:30 carry no source: the mode and the
    position's agree (copies are bought with agree=0) tell it."""
    if row["source"]:
        return row["source"]
    if row["mode"] == "pump":
        return "sniper"
    return "kopie" if row["agree"] == 0 else "bot"


def _source_stats(rows: list) -> list[dict]:
    out = []
    for src in ("bot", "kopie", "sniper"):
        rs = [r for r in rows if r["src"] == src]
        wins = [r for r in rs if (r["sol"] or 0) > 0]
        losses = [r for r in rs if (r["sol"] or 0) <= 0]

        def avg(xs):
            return round(sum(x["pnl_pct"] or 0 for x in xs) / len(xs), 1) if xs else None
        aw, al = avg(wins), avg(losses)
        out.append({"source": src, "n": len(rs), "wins": len(wins),
                    "win_rate": round(100 * len(wins) / len(rs)) if rs else None,
                    "avg_win_pct": aw, "avg_loss_pct": al,
                    "per_trade_pct": avg(rs),
                    "breakeven_win_rate": (round(100 * -al / (aw - al)) if aw is not None and al is not None
                                           and aw - al > 0 else None),
                    "net_sol": round(sum(r["sol"] or 0 for r in rs), 4)})
        out[-1]["verdict"] = edge_verdict(out[-1])
    return out


FOCUS_MIN_TRADES = 10


def edge_verdict(x: dict) -> str:
    """One Dutch line on whether a source makes money per trade (user 2026-12-10: "Zet dit op
    main focus"). Display only; it changes nothing in the trading."""
    n, pt = x["n"], x.get("per_trade_pct")
    if not n or pt is None:
        return "nog geen verkopen"
    if n < FOCUS_MIN_TRADES:
        return f"pas {n} verkopen: te weinig om iets te zeggen"
    if pt < 0:
        need = x.get("breakeven_win_rate")
        extra = f"; nodig om quitte te spelen: {need}% groen" if need is not None else ""
        return f"verliest structureel: gem. {pt}% per trade{extra}"
    return f"wint gemiddeld +{pt}% per trade"


def overview(conn, now: float | None = None) -> dict:
    """Everything to keep exact track: the brakes, the result per part of the bot, every sale of
    today and the sniper's funnel. Read-only."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = now or time.time()
    local = datetime.fromtimestamp(now, ZoneInfo("Europe/Amsterdam"))
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    rows = _rows(conn, "SELECT e.ts, e.mint, e.symbol, e.reason, e.pnl_pct, e.size_sol, e.mode, e.source, "
                       "COALESCE(e.net_pnl_sol, e.gross_pnl_sol) AS sol, p.agree, p.entry_ts "
                       "FROM exits e LEFT JOIN positions p ON p.mint = e.mint ORDER BY e.ts")
    allr = [{"ts": r["ts"], "symbol": r["symbol"], "reason": r["reason"], "pnl_pct": r["pnl_pct"],
             "size_sol": r["size_sol"], "sol": r["sol"], "src": exit_source(r),
             "hold_s": (r["ts"] - r["entry_ts"]) if r["entry_ts"] and r["entry_ts"] <= r["ts"] else None}
            for r in rows]
    today = [r for r in allr if r["ts"] >= midnight]

    stack = CONFIG.stack_size_sol
    total_net = sum(r["sol"] or 0 for r in allr)
    sniper_open, sniper = 0, None
    try:
        from . import fastclimb
        eng = fastclimb.ENGINE
        if eng is not None:
            m = eng.momentum
            sniper_open = len(eng.positions)
            rej = sorted(((k, v) for k, v in m.rejections.items() if v), key=lambda kv: -kv[1])
            sniper = {"status": eng.status, "since": eng.started_at, "seen": m.launches_seen, "passed": m.passed,
                      "passed_volume": getattr(m, "passed_volume", 0), "open": sniper_open,
                      "rejects": [{"reason": SNIPER_REJECT_NL.get(k, k), "n": v} for k, v in rej[:6]]}
    except Exception:  # noqa: BLE001  the overview never breaks the dashboard
        sniper = None
    limits = [
        {"name": "Totaalverlies-rem", "used": round(max(-total_net, 0), 4),
         "max": round(CONFIG.total_loss_limit_pct / 100 * stack, 4), "unit": "SOL",
         "note": "bij het maximum zet de bot zichzelf uit en verkoopt alles"},
        {"name": "Daglimiet", "used": round(max(-db.net_pnl_today_sol(), 0), 4),
         "max": round(CONFIG.daily_loss_limit_pct / 100 * stack, 4), "unit": "SOL", "note": "verlies vandaag (UTC)"},
        {"name": "Buys dit uur", "used": db.buys_in_last_hour(), "max": CONFIG.max_trades_per_hour, "unit": "",
         "note": "bot en kopieën"},
        {"name": "Open posities", "used": len(db.open_positions()), "max": CONFIG.max_open_positions, "unit": "",
         "note": "bot, kopieën en sniper samen"},
        {"name": "Sniper open", "used": sniper_open, "max": CONFIG.fc_max_positions, "unit": "", "note": ""},
    ]
    return {"limits": limits, "today": _source_stats(today), "total": _source_stats(allr),
            "today_net_sol": round(sum(r["sol"] or 0 for r in today), 4), "total_net_sol": round(total_net, 4),
            "trades_today": [{**r, "reason": r["reason"]} for r in reversed(today)][:60],
            "sniper": sniper}


EXPORT_TABLES = {   # table -> rows kept, newest first; no keys or RPC URLs live in these tables
    "exits": 2000, "positions": 500, "orders": 2000, "events": 1500, "decisions": 1000, "shadow": 1000,
}


def export_data(now: float | None = None) -> dict:
    """Every trade, position and decision as one JSON file, to download from
    the dashboard for analysis by Claude.
    Read-only, behind the same login as the dashboard."""
    now = time.time() if now is None else now
    out: dict = {"exported_at": now, "exported_at_text": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now)),
                 "note": "coredesk export: ts is Unix time (UTC). exits = closed trades with result; "
                         "source bot/kopie/sniper; pnl_pct after costs for live trades.",
                 "settings": _export_settings()}
    with db.connect() as conn:
        conn.row_factory = sqlite3.Row
        for table, limit in EXPORT_TABLES.items():
            try:
                rows = conn.execute(f"SELECT * FROM {table} ORDER BY ts DESC LIMIT ?" if table != "positions"
                                    else f"SELECT * FROM {table} ORDER BY entry_ts DESC LIMIT ?", (limit,)).fetchall()
                out[table] = [dict(r) for r in rows]
            except Exception as exc:  # noqa: BLE001  an older database may miss a table
                out[table] = {"error": type(exc).__name__}
        try:
            out["overview"] = overview(conn, now)
        except Exception as exc:  # noqa: BLE001
            out["overview"] = {"error": type(exc).__name__}
    return out


def _export_settings() -> dict:
    """The trading settings, never a key: names that could hold a secret are skipped."""
    secret = ("KEY", "TOKEN", "SECRET", "PASSWORD", "RPC_URL", "PRIVATE", "TOPIC")
    out = {}
    for name, value in vars(CONFIG).items():
        if any(s in name.upper() for s in secret) or "url" in name.lower():
            continue
        if isinstance(value, (bool, int, float, str)) or value is None:
            out[name] = value
    return out


SLOW_TTL = 20.0               # 24-hour and 7-day statistics: rebuilt at most every 20 s, not every refresh
_slow_cache: dict = {"at": -1e9, "data": None}


def _slow_parts(conn) -> dict:
    """The expensive, slow-moving parts of the state (counts over a day or a week, the
    learning scores, the night recap). They change over minutes, so one build is reused
    for SLOW_TTL seconds; the fast parts (positions, brakes, the last coin) stay live."""
    if _slow_cache["data"] is not None and time.monotonic() - _slow_cache["at"] < SLOW_TTL:
        return _slow_cache["data"]
    now = time.time()
    week, day, hour_ago = now - 7 * 86400, now - 86400, now - 3600
    scanned = _rows(conn, "SELECT COUNT(DISTINCT mint) AS n FROM scans")
    passed = _rows(conn, "SELECT COUNT(DISTINCT mint) AS n FROM decisions WHERE stage='guard' AND outcome='pass'")
    learn_shadows = _rows(conn, "SELECT mint, ts, change_pct FROM shadow WHERE ts>? AND resolved_ts IS NOT NULL",
                          (week,))
    learn_votes = _rows(conn, "SELECT agent, vote, mint, ts FROM votes WHERE ts>? AND mint IN "
                              "(SELECT mint FROM shadow WHERE ts>? AND resolved_ts IS NOT NULL)", (week, week))
    shadow_rows = _rows(conn, "SELECT reason, resolved_ts, change_pct FROM shadow WHERE ts>?", (week,))
    funnel_rows = _rows(conn, "SELECT stage, outcome, COUNT(DISTINCT mint) AS n FROM decisions WHERE ts>? "
                              "GROUP BY stage, outcome", (day,))
    copy_signals = _rows(conn, "SELECT COUNT(*) AS n FROM events WHERE kind='copy' AND ts>?", (day,))
    day_cards = _rows(conn, "SELECT ts, text, data_json FROM events WHERE kind='card' AND ts>? "
                            "ORDER BY id DESC LIMIT 3000", (day,))
    reasons: dict[str, int] = {}
    for row in day_cards:
        if row["text"] == "watched":  # same coin as its reject card; count the reason once
            continue
        key = reason_key(_data(row).get("steps", []))
        if key:
            reasons[key] = reasons.get(key, 0) + 1
    fr = {(f["stage"], f["outcome"]): f["n"] for f in funnel_rows}
    r = report.build("live" if CONFIG.live_trading else "paper")
    data = {
        "scanned": scanned[0]["n"] if scanned else 0,
        "passed": passed[0]["n"] if passed else 0,
        "learn": learn.scorecard(learn_votes, learn_shadows),
        "votetest": votetest.from_db(conn),
        "missed": [{**m, "reason": REASON_NL.get(m["reason"], m["reason"])} for m in shadow.summarize(shadow_rows)],
        "reasons": [{"reason": k, "n": n} for k, n in sorted(reasons.items(), key=lambda kv: -kv[1])[:8]],
        "speed": {"checked_hour": sum(1 for row in day_cards if row["ts"] > hour_ago),
                  "checked_day": len(day_cards),
                  "scan_every": CONFIG.scout_poll_seconds, "risk_every": CONFIG.risk_poll_seconds},
        "funnel": {"found": sum(n for (st, _), n in fr.items() if st == "guard"),
                   "copy": copy_signals[0]["n"] if copy_signals else 0,
                   "guard_killed": fr.get(("guard", "reject"), 0) + fr.get(("guard", "error"), 0),
                   "core_killed": fr.get(("core", "reject"), 0),
                   "bought": fr.get(("executor", "pass"), 0)},
        "recap": {k: r[k] for k in ("start_sol", "end_sol", "multiple", "scanned", "passed_guard", "closed", "wins",
                                    "losses", "net_sol", "costs_sol", "meets_paper_bar")}
                 | {"best": (r["best"] or {}).get("symbol"), "best_sol": (r["best"] or {}).get("pnl_sol"),
                    "worst": (r["worst"] or {}).get("symbol"), "worst_sol": (r["worst"] or {}).get("pnl_sol")},
    }
    _slow_cache.update(at=time.monotonic(), data=data)
    return data


def _status_parts(conn, open_pos: list) -> dict:
    """Rows for the status block, the position details and the coin timelines (status.py)."""
    now = time.time()
    mints = [p["mint"] for p in open_pos]
    q = ",".join("?" * len(mints))
    orders, partials = {}, {}
    if mints:
        for o in _rows(conn, f"SELECT mint, side, status, ts, size_sol FROM orders WHERE mint IN ({q}) "
                             f"ORDER BY ts DESC", mints):
            orders.setdefault(o["mint"], {"side": o["side"], "status": o["status"], "ts": o["ts"],
                                          "size_sol": o["size_sol"]})
        entry = {p["mint"]: p["entry_ts"] or 0 for p in open_pos}
        for e in _rows(conn, f"SELECT mint, ts, COALESCE(net_pnl_sol, gross_pnl_sol) AS sol FROM exits "
                             f"WHERE mint IN ({q})", mints):
            if e["ts"] >= entry[e["mint"]]:   # a half-sale of this same position
                partials[e["mint"]] = (partials.get(e["mint"]) or 0.0) + (e["sol"] or 0.0)
    decisions = _rows(conn, "SELECT ts, mint, stage, outcome, reason, detail_json FROM decisions "
                            "WHERE ts>? ORDER BY id DESC LIMIT 300", (now - 1800,))
    seen: list[str] = []
    for d in decisions:
        if d["mint"] not in seen:
            seen.append(d["mint"])
    seen = seen[:12]
    decisions = [d for d in decisions if d["mint"] in seen]
    votes, symbols, tl_orders = {}, {}, {}
    if seen:
        q2 = ",".join("?" * len(seen))
        for v in _rows(conn, f"SELECT mint, MAX(symbol) AS symbol, COUNT(*) AS n, SUM(vote='yes') AS yes, "
                             f"SUM(vote='no') AS no FROM votes WHERE mint IN ({q2}) AND ts>? GROUP BY mint",
                       (*seen, now - 1800)):
            votes[v["mint"]] = {"n": v["n"], "yes": v["yes"] or 0, "no": v["no"] or 0}
            symbols[v["mint"]] = v["symbol"]
        for e in _rows(conn, f"SELECT mint, symbol FROM events WHERE mint IN ({q2}) AND symbol IS NOT NULL "
                             f"AND ts>? GROUP BY mint", (*seen, now - 1800)):
            symbols.setdefault(e["mint"], e["symbol"])
        for o in _rows(conn, f"SELECT mint, status, ts FROM orders WHERE mint IN ({q2}) AND side='buy' AND ts>? "
                             f"ORDER BY ts DESC", (*seen, now - 1800)):
            tl_orders.setdefault(o["mint"], {"status": o["status"], "ts": o["ts"]})
    scout_ts = _rows(conn, "SELECT MAX(ts) AS ts FROM scans")
    buys_hour = _rows(conn, "SELECT COUNT(*) AS n FROM orders WHERE side='buy' AND status IN "
                            "('filled','simulated','Success') AND ts>?", (now - 3600,))
    return {"orders": orders, "partials": partials, "decisions": decisions, "votes": votes, "symbols": symbols,
            "tl_orders": tl_orders, "scout_ts": scout_ts[0]["ts"] if scout_ts else None,
            "buys_hour": buys_hour[0]["n"] if buys_hour else None}


def status_block(top: dict, open_pos: list, ov: dict, wallet: dict, desk_balance: float) -> dict:
    from . import copywatch, fastclimb
    now = time.time()
    live = CONFIG.live_trading
    if live:
        # last known balance, even when old (its age shows under "Databronnen"); the buy itself
        # reads the balance again on-chain, so an old reading never lets a buy through
        sol = wallet.get("sol") if wallet.get("enabled") else None
        free = None if sol is None else max(0.0, sol - CONFIG.live_sol_reserve)
        value = wallet.get("value_sol") if sol is not None else None
        wallet_ts = now - wallet["age_s"] if wallet.get("age_s") is not None else None
    else:
        used = sum(p["size_sol"] or 0 for p in open_pos)
        free, value, wallet_ts = max(0.0, desk_balance - used), desk_balance, now
    nxt = status.next_buy_sol(free, guard.position_size_lamports() / 1e9)
    loss_today = max(-db.net_pnl_today_sol(), 0.0)
    loss_total = max(-(ov.get("total_net_sol") or 0.0), 0.0)
    try:
        sniper_pause = fastclimb.loss_streak_pause() if CONFIG.fastclimb else None
    except Exception:  # noqa: BLE001  unknown, shown as such
        sniper_pause = "onbekend"
    can, why = status.buy_verdict(loss_kill(), live, free, nxt)
    health_rows = health.view()
    try:
        sniper_status = fastclimb.ENGINE.status if fastclimb.ENGINE else None
    except Exception:  # noqa: BLE001  unknown counts as not running
        sniper_status = None
    readiness = ready.readiness(live=live, free_sol=free, next_buy=nxt, wallet_value=value,
                                health_rows=health_rows, sniper_status=sniper_status, kill=loss_kill(),
                                paused=loop.paused(), goal_hit=status.goal_reached(), floor_hit=status.floor_reached(),
                                main_rpc=(rpc.health_rows() or [None])[0])
    prices_ts = min((risk.PRICE_TS.get(p["mint"]) or 0 for p in open_pos if p["mode"] != "pump"), default=None) \
        or risk.LAST_CHECK["ts"]
    return {
        "can_buy": can, "why": why, "live": live, "ready": readiness,
        "free_sol": free, "next_buy_sol": nxt, "wallet_value_sol": value,
        "open_n": len(open_pos), "open_max": CONFIG.max_open_positions,
        "trade_net_today_sol": ov.get("today_net_sol"), "trade_net_total_sol": ov.get("total_net_sol"),
        "per_source_today": [{"source": r["source"], "n": r["n"], "net_sol": r["net_sol"]} for r in ov.get("today", [])],
        "brakes": status.brakes(paused=loop.paused(), flatten=loop.flatten_requested(), loss_today=loss_today,
                                loss_total=loss_total, open_n=len(open_pos), buys_hour=top["buys_hour"],
                                wallet_value=value, sniper_on=CONFIG.fastclimb, sniper_pause=sniper_pause,
                                free_sol=free, next_buy=nxt),
        "sources": status.source_rows(now, wallet_ts=wallet_ts, prices_ts=prices_ts, scout_ts=top["scout_ts"],
                                      copy_ts=copywatch._last.get("poll") or None,
                                      solprice_ts=solprice._state.get("ts"), health=health_rows)
                   + rpc.health_rows(),
        "positions": status.position_rows(open_pos, top["orders"], top["partials"], risk.PRICE_TS, now),
        "timeline": status.timeline(top["decisions"], top["votes"], top["tl_orders"], top["symbols"]),
        "copy_list_n": len(copywallets.entries()),
    }


def loss_kill() -> str | None:
    return loop.kill_switch()


def build_state() -> dict:
    if not Path(CONFIG.db_path).exists():
        db.init_db()
    conn = sqlite3.connect(f"file:{CONFIG.db_path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        exits = _rows(conn, "SELECT ts, symbol, reason, pnl_pct, gross_pnl_sol, net_pnl_sol, mode FROM exits "
                            "ORDER BY ts")
        open_pos = _rows(conn, "SELECT mint, symbol, entry_ts, entry_price_usd, last_price_usd, peak_price_usd, "
                               "size_sol, agree, mode, trailing_armed FROM positions WHERE status='open' "
                               "ORDER BY entry_ts DESC")
        events = _rows(conn, "SELECT ts, kind, symbol, text, data_json FROM events ORDER BY id DESC LIMIT 40")
        trade_events = _rows(conn, "SELECT id, ts, kind, symbol, text FROM events WHERE kind IN ('buy','sell') "
                                   "ORDER BY id DESC LIMIT 10")
        buys_total = _rows(conn, "SELECT COUNT(*) AS n FROM events WHERE kind='buy'")
        cards = _rows(conn, "SELECT ts, symbol, text, data_json FROM events WHERE kind='card' ORDER BY id DESC "
                            "LIMIT 9")
        # The core diagram shows the last coin the agents actually voted on (a coin the filter
        # rejected never reaches them, and showed as a misleading "0/8 ja").
        voted_cards = _rows(conn, "SELECT ts, symbol, text, data_json FROM events WHERE kind='card' "
                                  "AND data_json LIKE '%\"agent\"%' ORDER BY id DESC LIMIT 1")
        checking = _rows(conn, "SELECT ts, symbol, data_json FROM events WHERE kind='checking' ORDER BY id DESC "
                               "LIMIT 1")
        recent_votes = _rows(conn, "SELECT agent, vote, note, symbol FROM votes ORDER BY id DESC LIMIT 400")
        hour_votes = _rows(conn, "SELECT agent, COUNT(*) AS n, SUM(vote='yes') AS yes FROM votes WHERE ts>? "
                                 "GROUP BY agent", (time.time() - 3600,))
        total_yes = _rows(conn, "SELECT COUNT(*) AS n FROM votes WHERE vote='yes'")
        log_events = _rows(conn, "SELECT ts, kind, symbol, text, data_json FROM events "
                                 "WHERE kind IN ('card','buy','sell','found','kill','copy') ORDER BY id DESC LIMIT 14")
        day = time.time() - 86400
        held_mints = _rows(conn, "SELECT mint, entry_ts FROM positions WHERE entry_ts>?", (day,))
        ov = overview(conn)
        slow = _slow_parts(conn)
        top = _status_parts(conn, open_pos)
    finally:
        conn.close()

    stack = CONFIG.stack_size_sol
    bal, curve = stack, [stack]
    for e in exits:
        bal += e["net_pnl_sol"] if e["net_pnl_sol"] is not None else (e["gross_pnl_sol"] or 0.0)
        curve.append(bal)
    wins = sum(1 for e in exits if (e["net_pnl_sol"] if e["net_pnl_sol"] is not None else e["gross_pnl_sol"] or 0) > 0)
    perf = performance(exits, stack)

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

    day_exits = [e for e in exits if e["ts"] > time.time() - 86400]
    funnel = {**slow["funnel"], "stops": sum(1 for e in day_exits if e["reason"] == "stop_loss"),
              "wins": sum(1 for e in day_exits if (e["pnl_pct"] or 0) > 0)}
    wallets = []
    for e in copywallets.entries():
        w = {**e, **copywatch.summary(e["address"])}
        if w["last"]:
            w["last"]["copied"] = copied_this_buy(w["last"], held_mints)
        wallets.append(w)

    wallet_view = walletbal.view(bal)
    return {
        "now": time.time(),
        "status": status_block(top, open_pos, ov, wallet_view, bal),
        "mode": "live" if CONFIG.live_trading else "paper",
        "wallet": wallet_view,
        "stack": stack, "balance": bal, "multiple": bal / stack if stack else 1.0,
        "wins": wins, "losses": len(exits) - wins, "trades": len(exits), "curve": curve, "perf": perf,
        "today": today_summary(exits),
        "scanned": slow["scanned"], "signals": total_yes[0]["n"] if total_yes else 0,
        "open": [{"symbol": p["symbol"], "size_sol": p["size_sol"], "agree": p["agree"],
                  "pnl_pct": ((p["last_price_usd"] or 0) / p["entry_price_usd"] - 1) * 100 if p["entry_price_usd"] else 0,
                  "trailing": bool(p["trailing_armed"])} for p in open_pos],
        "exits": [{"symbol": e["symbol"], "ts": e["ts"], "reason": e["reason"], "pnl_pct": e["pnl_pct"],
                   "sol": e["net_pnl_sol"] if e["net_pnl_sol"] is not None else e["gross_pnl_sol"]}
                  for e in reversed(exits[-25:])],
        "ticker": [{"id": e["id"], "ts": e["ts"], "kind": e["kind"], "symbol": e["symbol"], "text": e["text"]}
                   for e in trade_events],
        "buys_total": buys_total[0]["n"] if buys_total else 0,
        "passed": slow["passed"],
        "sol_usd": solprice.usd(),
        "sol_eur": solprice.eur(),
        "open_value_sol": sum((p["size_sol"] or 0) * ((p["last_price_usd"] or 0) / p["entry_price_usd"] if p["entry_price_usd"] else 1)
                              for p in open_pos),
        "wallet_hist": wallethist.view(),
        "log": [log_row(e) for e in log_events],
        "feed": [{"ts": e["ts"], "kind": e["kind"], "text": e["text"]} for e in events if e["kind"] not in ("card", "checking")][:20],
        "agents": agent_cards, "min_agree": CONFIG.min_agree,
        "checking": now_checking, "latest": card(cards[0]) if cards else None,
        "latest_voted": card(voted_cards[0]) if voted_cards else None,
        "done": [card(c) for c in cards[1:9]],
        "kill": loop.kill_switch(),
        "paused": loop.paused(),
        "flatten_pending": loop.flatten_requested(),
        "connections": connections(),
        "claude_report": claudereport.load(),
        "callouts": callout.recent(),
        "reasons": slow["reasons"],
        "speed": {**slow["speed"], "queue": len(scout.PENDING)},
        "learn": slow["learn"],
        "votetest": slow["votetest"],
        "copy_wallets": wallets, "funnel": funnel, "overview": ov,
        "missed": slow["missed"], "recap": slow["recap"], "slow_age_s": round(time.monotonic() - _slow_cache["at"], 1),
        "rules": {"size_pct": CONFIG.compounder_pct or CONFIG.position_size_pct,
                  "compounder": CONFIG.compounder_pct > 0, "goal_sol": CONFIG.goal_stop_sol,
                  "stop": CONFIG.stop_loss_pct,
                  "trail_after": CONFIG.trailing_trigger_pct if risk.video_profile() else risk.ARM_PCT,
                  "trail": CONFIG.trailing_stop_pct if risk.video_profile() else risk.TRAIL_TIERS[-1][1],
                  "max_open": CONFIG.max_open_positions, "max_hour": CONFIG.max_trades_per_hour,
                  "daily": CONFIG.daily_loss_limit_pct},
    }


COPIED_WITHIN_SECONDS = 300


def copied_this_buy(last: dict, positions) -> bool:
    """"bot kocht mee" only when the desk opened this coin within 5 minutes after
    this wallet's buy, not for any buy of the same coin earlier that day
    ($MAXX, 2026-12-09: the card said "bot kocht mee" while the guard rejected it)."""
    ts = last.get("ts") or 0
    return any(p["mint"] == last.get("mint") and 0 <= (p["entry_ts"] or 0) - ts <= COPIED_WITHIN_SECONDS
               for p in positions)


PAGE = (Path(__file__).parent / "dashboard.html")


STATIC = Path(__file__).parent / "static"
LOGIN_PAGE = """<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Grok Bot">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="theme-color" content="#05070a">
<link rel="apple-touch-icon" href="/icon.png"><link rel="manifest" href="/manifest.webmanifest"><title>Grok Bot</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#05070a;color:#e9eef4;
font:16px -apple-system,system-ui,sans-serif}form{width:min(340px,88vw);display:grid;gap:12px}
h1{font-size:22px;margin:0}p{color:#7d8794;font-size:13px;margin:0}
input{font-size:17px;padding:14px;border-radius:14px;border:1px solid #1b222c;background:#0d1117;color:#e9eef4}
button{font-size:17px;font-weight:700;padding:14px;border:0;border-radius:14px;background:#2ee88a;color:#05070a}
.err{color:#ff4d6a}</style></head><body><form method="post" action="/login">
<h1>Grok Bot</h1><p>Vul je DASHBOARD_TOKEN in. Je telefoon onthoudt hem 30 dagen.</p>__ERR__
<input type="text" name="username" value="core-desk" autocomplete="username" hidden>
<input type="password" name="key" autocomplete="current-password" placeholder="Wachtwoord" required autofocus>
<button type="submit">Inloggen</button></form></body></html>"""
MANIFEST = {"name": "Grok Bot", "short_name": "Grok Bot", "start_url": "/", "display": "standalone",
            "background_color": "#05070a", "theme_color": "#05070a",
            "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}]}


class Handler(BaseHTTPRequestHandler):
    server_version = "GrokBot"
    sys_version = ""

    def _send(self, code: int, body: bytes, ctype: str, headers: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self'; frame-ancestors 'none'; form-action 'self'")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _token_ok(self, given: str) -> bool:
        token = CONFIG.dashboard_token
        return bool(token) and hmac.compare_digest(given.encode(), token.encode())

    def _cookie(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                return value
        return ""

    def _authorized(self, query: dict | None = None) -> bool:
        if not CONFIG.dashboard_token:
            return True
        given = ((query or {}).get("key") or [""])[0] or self._cookie()
        return self._token_ok(given)

    def _set_cookie_and_go_home(self, token: str) -> None:
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
        self.send_response(303)
        self.send_header("Set-Cookie", f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}")
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _login_page(self, code: int = 401, error: str = "") -> None:
        err = f'<p class="err">{error}</p>' if error else ""
        self._send(code, LOGIN_PAGE.replace("__ERR__", err).encode(), "text/html; charset=utf-8")

    def _form(self) -> dict:
        length = min(int(self.headers.get("Content-Length") or 0), 4096)
        return parse_qs(self.rfile.read(length).decode("utf-8", "replace"))

    def do_GET(self):  # noqa: N802
        with tracing.server_span("GET", urlparse(self.path).path, self.headers):
            self._do_GET()

    def _do_GET(self):
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        if path == "/healthz":
            self._send(200, b"ok", "text/plain")
            return
        if path == "/manifest.webmanifest":
            self._send(200, json.dumps(MANIFEST).encode(), "application/manifest+json")
            return
        if path in ("/icon.png", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            self._send(200, (STATIC / "icon.png").read_bytes(), "image/png")
            return
        if not self._authorized(query):
            if path.startswith("/api/"):
                self._send(401, b'{"error": "login"}', "application/json")
            else:
                self._login_page(error="Verkeerde code." if "key" in query else "")
            return
        if "key" in query:  # remember it in a cookie and drop it from the address bar
            self._set_cookie_and_go_home(query["key"][0])
            return
        if path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            try:
                self._send(200, cached_state(), "application/json")
            except Exception as exc:  # noqa: BLE001
                # Logged with the stack, so a broken dashboard is visible in Railway's logs
                # instead of only "geen verbinding" on the phone (2026-12-09 audit).
                logger.exception("dashboard state failed")
                self._send(500, json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:120]}"}).encode(),
                           "application/json")
        elif path == "/api/callout":
            from . import callout
            d = callout.draft((query.get("mint") or [""])[0])
            self._send(200 if d else 404, json.dumps(d or {"error": "onbekende coin"}).encode(), "application/json")
        elif path == "/api/export":
            body = json.dumps(export_data(), default=str, ensure_ascii=False, indent=1).encode()
            self._send(200, body, "application/json; charset=utf-8",
                       {"Content-Disposition": 'attachment; filename="coredesk-export.json"'})
        elif path == "/api/fastclimb":
            from . import fastclimb
            self._send(200, json.dumps(fastclimb.current_report() or {"status": "OFF"}, default=str).encode(),
                       "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):  # noqa: N802
        with tracing.server_span("POST", urlparse(self.path).path, self.headers):
            try:
                self._do_POST()
            finally:
                _state_cache["at"] = 0.0   # pause, flatten or a wallet change shows on the next refresh

    def _do_POST(self):
        path = urlparse(self.path).path
        if path == "/login":
            given = (self._form().get("key") or [""])[0]
            if CONFIG.dashboard_token and self._token_ok(given):
                self._set_cookie_and_go_home(given)
            else:
                time.sleep(1)  # slows down guessing
                self._login_page(error="Verkeerde code.")
            return
        if path == "/api/claude-report":  # its own token; can only replace the report text
            if not claudereport.token_ok(self.headers.get("Authorization")):
                time.sleep(1)
                self._send(401, b'{"error": "token"}', "application/json")
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64 * 1024:
                self._send(413, b'{"error": "te groot"}', "application/json")
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                rep = claudereport.save(body.get("title") or "Claude-agents", body.get("text") or "",
                                        body.get("verdict") or "")
            except (ValueError, AttributeError):
                self._send(400, b'{"error": "json"}', "application/json")
                return
            db.log_event("info", f"Nieuw rapport van de Claude-agents: {rep['title']}")
            self._send(200, json.dumps({"ok": True, "at": rep["at"]}).encode(), "application/json")
            return
        # Controls: cookie only (never ?key=), plus a header a cross-site form cannot send.
        if not self._authorized() or self.headers.get("X-Desk") != "1":
            self._send(401, b'{"error": "login"}', "application/json")
            return
        if path == "/api/pause":
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1024)) or b"{}")
            flag = Path(CONFIG.pause_flag_path)
            flag.parent.mkdir(parents=True, exist_ok=True)
            if body.get("on"):
                flag.touch()
                db.log_event("kill", "Live UIT gezet vanaf het dashboard: geen nieuwe buys, exits lopen door")
            else:
                flag.unlink(missing_ok=True)
                db.log_event("info", "Live AAN gezet vanaf het dashboard")
            self._send(200, json.dumps({"paused": flag.exists()}).encode(), "application/json")
        elif path == "/api/copy-wallets":
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 2048)) or b"{}")
            addr = str(body.get("address") or "").strip()
            if body.get("action") == "remove":
                ok, err = copywallets.remove(addr), None
                if ok:
                    db.log_event("info", f"COPY volgt wallet {addr[:4]}…{addr[-4:]} niet meer")
            else:
                err = copywallets.add(addr, str(body.get("label") or ""))
                ok = err is None
                if ok:
                    db.log_event("info", f"COPY volgt nu ook wallet {addr[:4]}…{addr[-4:]}")
            self._send(200 if ok else 400, json.dumps({"ok": ok, "error": err,
                                                       "wallets": [{**e, **copywatch.summary(e["address"])}
                                                                   for e in copywallets.entries()]}).encode(), "application/json")
        elif path == "/api/flatten":
            flag = Path(CONFIG.flatten_flag_path)
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.touch()
            db.log_event("kill", "Alles verkopen gevraagd vanaf het dashboard")
            self._send(200, b'{"flatten": true}', "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *args):  # quiet: request lines can carry ?key=
        pass


def serve() -> None:
    problem = bind_problem()
    if problem:
        raise SystemExit(problem)
    db.init_db()
    server = ThreadingHTTPServer((CONFIG.dashboard_host, CONFIG.dashboard_port), Handler)
    print(f"dashboard on http://{CONFIG.dashboard_host}:{CONFIG.dashboard_port}")
    server.serve_forever()
