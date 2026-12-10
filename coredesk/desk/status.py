"""The block at the top of the dashboard: can the bot buy right now, and why
not; free SOL; every brake as actief / uit / geraakt / onbekend; how fresh each
data source is; the open positions with their stop, quote age and last order;
and one timeline per checked coin. Read-only: nothing here changes a decision.

Missing data is reported as unknown (None / "onbekend"), never as zero."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .config import CONFIG

# How old a reading may be before the dashboard calls it "oud".
FRESH_SECONDS = {"wallet": 120, "prices": 30, "scout": 180, "copy": 120, "solprice": 180}
ACTIEF, UIT, GERAAKT, ONBEKEND = "actief", "uit", "geraakt", "onbekend"


def freshness(age: float | None, limit: float) -> str:
    if age is None:
        return ONBEKEND
    return "vers" if age <= limit else "oud"


def _age(ts: float | None, now: float) -> float | None:
    return None if not ts else max(0.0, now - ts)


def source_rows(now: float, *, wallet_ts: float | None, prices_ts: float | None, scout_ts: float | None,
                copy_ts: float | None, solprice_ts: float | None, health: list[dict]) -> list[dict]:
    rows = []
    for key, name, ts in (("wallet", "Wallet-saldo", wallet_ts), ("prices", "Koersen open posities", prices_ts),
                          ("scout", "Nieuwe coins (scout)", scout_ts), ("copy", "Gevolgde wallets (COPY)", copy_ts),
                          ("solprice", "SOL-prijs", solprice_ts)):
        age = _age(ts, now)
        rows.append({"name": name, "age_s": None if age is None else round(age), "state": freshness(age, FRESH_SECONDS[key])})
    for h in health:  # every external API the guard and agents use, last 10 minutes
        state = "vers" if h.get("healthy") else ("fout" if h.get("fail_n") else ONBEKEND)
        rows.append({"name": h["name"], "age_s": None, "state": state,
                     "note": f"{h.get('ok_n', 0)} ok, {h.get('fail_n', 0)} fout in 10 min"})
    return rows


def next_buy_sol(free_sol: float | None, position_sol: float) -> float | None:
    """What the next buy would cost: COMPOUNDER_PCT of the free SOL, or the fixed size."""
    if CONFIG.compounder_pct > 0:
        if free_sol is None:
            return None
        size = max(0.0, free_sol) * CONFIG.compounder_pct / 100
        return size if size >= CONFIG.compounder_min_sol else 0.0
    return position_sol


def _flag_hit(path: str, level: float) -> bool:
    flag = Path(path)
    try:
        return level > 0 and flag.exists() and flag.read_text().strip() == f"{level:.4f}"
    except OSError:
        return False


def _paused() -> bool:
    return Path(CONFIG.pause_flag_path).exists()


def goal_reached() -> bool:
    """Goal hit and the desk still paused by it. Once the user lifts the pause the flag only stops
    the same goal from firing twice; it no longer blocks buying (2026-12-10: the dashboard said
    "koopt nu niet" while the pause was off and the bot could buy)."""
    return _flag_hit(CONFIG.goal_stop_flag_path, CONFIG.goal_stop_sol) and _paused()


def floor_reached() -> bool:
    """Floor hit and the desk still paused by it (see goal_reached)."""
    return _flag_hit(CONFIG.floor_stop_flag_path, CONFIG.floor_stop_sol) and _paused()


def floor_spent() -> bool:
    """Floor already hit and the pause lifted: this floor will not fire again."""
    return _flag_hit(CONFIG.floor_stop_flag_path, CONFIG.floor_stop_sol) and not _paused()


def brakes(*, paused: bool, flatten: bool, loss_today: float | None, loss_total: float | None, open_n: int,
           buys_hour: int | None, wallet_value: float | None, sniper_on: bool, sniper_pause: str | None,
           free_sol: float | None, next_buy: float | None) -> list[dict]:
    stack = CONFIG.stack_size_sol

    def limit(name, used, pct, what):
        cap = pct / 100 * stack
        if pct <= 0:
            return {"name": name, "state": UIT, "detail": "staat uit"}
        if used is None:
            return {"name": name, "state": ONBEKEND, "detail": f"max {cap:.3f} SOL {what}"}
        return {"name": name, "state": GERAAKT if used >= cap else ACTIEF,
                "detail": f"{used:.3f} van {cap:.3f} SOL {what}"}

    out = [
        {"name": "Pauze", "state": GERAAKT if paused else UIT, "label": "aan" if paused else "uit",
         "detail": "gepauzeerd: geen nieuwe buys" if paused else "niet gepauzeerd"},
        {"name": "Alles verkopen", "state": GERAAKT if flatten else UIT, "label": "loopt" if flatten else "uit",
         "detail": "loopt: verkoopt tot alles dicht is" if flatten else "niet aangevraagd"},
        limit("Daglimiet", loss_today, CONFIG.daily_loss_limit_pct, "verlies vandaag"),
        limit("Totaalverlies-rem", loss_total, CONFIG.total_loss_limit_pct, "verlies totaal"),
        {"name": "Max open", "state": GERAAKT if open_n >= CONFIG.max_open_positions else ACTIEF,
         "detail": f"{open_n} van {CONFIG.max_open_positions}"},
        {"name": "Buys per uur", "state": ONBEKEND if buys_hour is None else
         (GERAAKT if buys_hour >= CONFIG.max_trades_per_hour else ACTIEF),
         "detail": f"{'?' if buys_hour is None else buys_hour} van {CONFIG.max_trades_per_hour}"},
    ]
    if CONFIG.goal_stop_sol > 0:
        out.append({"name": "Doel-stop", "state": GERAAKT if goal_reached() else (ONBEKEND if wallet_value is None else ACTIEF),
                    "detail": f"bij {CONFIG.goal_stop_sol:.2f} SOL" + ("" if wallet_value is None else f", nu {wallet_value:.3f}")})
    else:
        out.append({"name": "Doel-stop", "state": UIT, "detail": "geen doel ingesteld"})
    if CONFIG.floor_stop_sol > 0 and floor_spent():
        out.append({"name": "Bodem-stop", "state": UIT,
                    "detail": f"{CONFIG.floor_stop_sol:.2f} SOL al geraakt, pauze opgeheven: gaat niet opnieuw af"})
    elif CONFIG.floor_stop_sol > 0:
        out.append({"name": "Bodem-stop", "state": GERAAKT if floor_reached() else (ONBEKEND if wallet_value is None else ACTIEF),
                    "detail": f"bij {CONFIG.floor_stop_sol:.2f} SOL" + ("" if wallet_value is None else f", nu {wallet_value:.3f}")})
    else:
        out.append({"name": "Bodem-stop", "state": UIT, "detail": "staat uit"})
    if not sniper_on:
        out.append({"name": "Sniper", "state": UIT, "detail": "staat uit"})
    else:
        out.append({"name": "Sniper", "state": GERAAKT if sniper_pause else ACTIEF, "detail": sniper_pause or "aan"})
    if free_sol is None:
        out.append({"name": "Saldo voor een koop", "state": ONBEKEND, "detail": "wallet-saldo onbekend"})
    else:
        ok = bool(next_buy) and free_sol >= next_buy
        out.append({"name": "Saldo voor een koop", "state": ACTIEF if ok else GERAAKT,
                    "detail": f"{free_sol:.3f} SOL vrij" + (f", volgende koop {next_buy:.3f}" if next_buy else ", te weinig")})
    return out


def buy_verdict(kill_reason: str | None, live: bool, free_sol: float | None, next_buy: float | None) -> tuple[bool, str]:
    """(can buy, why). The first blocker wins; unknown data blocks (fail closed)."""
    if kill_reason:
        return False, kill_reason
    if goal_reached():
        return False, f"doel van {CONFIG.goal_stop_sol:.2f} SOL gehaald: bot verkocht alles en pauzeert"
    if floor_reached():
        return False, f"bodem van {CONFIG.floor_stop_sol:.2f} SOL geraakt: bot verkocht alles en pauzeert"
    if live and free_sol is None:
        return False, "wallet-saldo onbekend: geen koop tot het weer gelezen is"
    if live and (not next_buy or free_sol < next_buy):
        return False, f"te weinig vrije SOL ({free_sol:.3f})"
    return True, "kan kopen: wacht op een coin die guard, agents en core haalt"


def position_rows(open_rows: list, orders: dict, partials: dict, price_ts: dict, now: float) -> list[dict]:
    """Open positions with source, entry, last price and its age, stop and trail, last order and
    realised part (half-sales) apart from the estimated open result."""
    from . import risk
    out = []
    for p in open_rows:
        entry, last, size = p["entry_price_usd"], p["last_price_usd"], p["size_sol"] or 0.0
        src = "sniper" if p["mode"] == "pump" else ("kopie" if p["agree"] == 0 else "bot")
        open_pct = (last / entry - 1) * 100 if entry and last else None
        row = {"mint": p["mint"], "symbol": p["symbol"], "source": src, "size_sol": size,
               "entry_ts": p["entry_ts"], "entry_price": entry, "last_price": last,
               "quote_age_s": None if src == "sniper" else (None if not price_ts.get(p["mint"])
                                                             else round(now - price_ts[p["mint"]])),
               "open_pct": open_pct,
               "open_sol_est": None if open_pct is None else size * open_pct / 100,
               "realised_sol": partials.get(p["mint"]),
               "order": orders.get(p["mint"])}
        if src == "sniper":
            row["stop"] = "sniper-regels (eigen stop)"
        elif entry:
            stop = entry * (1 + CONFIG.stop_loss_pct / 100)
            parts = [f"stop {CONFIG.stop_loss_pct:+.0f}%"]
            if p["trailing_armed"] and p["peak_price_usd"]:
                trail = risk.trailing_stop_price(entry, p["peak_price_usd"])
                parts.append(f"trail op {(trail / entry - 1) * 100:+.1f}%")
                stop = max(stop, trail)
            elif risk.video_profile():
                parts.append(f"trail vanaf +{CONFIG.trailing_trigger_pct:.0f}%")
            else:
                parts.append(f"helft bij +{risk.TP1_PCT:.0f}%")
            row["stop"] = ", ".join(parts)
            row["stop_price"] = stop
        else:
            row["stop"] = "onbekend: geen instapprijs"
        out.append(row)
    return out


STAGE_ORDER = ("found", "guard", "votes", "core", "veto", "order", "confirmed")


def timeline(decisions: list, votes: dict, orders: dict, symbols: dict) -> list[dict]:
    """One line per coin: gevonden -> guard -> stemmen -> core -> veto -> order -> bevestigd.
    `decisions` are rows (ts, mint, stage, outcome, reason, detail_json), newest first.
    A stage that never ran is None, not "no"."""
    by_mint: dict[str, dict] = {}
    order: list[str] = []
    for d in decisions:
        m = d["mint"]
        if m not in by_mint:
            by_mint[m] = {"mint": m, "symbol": symbols.get(m) or m[:6], "ts": d["ts"],
                          **{k: None for k in STAGE_ORDER}}
            by_mint[m]["found"] = {"ok": True}
            order.append(m)
        t = by_mint[m]
        stage, outcome, reason = d["stage"], d["outcome"], d["reason"] or ""
        if stage == "guard" and t["guard"] is None:
            t["guard"] = {"ok": outcome == "pass", "note": reason if outcome != "pass" else "alle checks ok"}
        elif stage == "core" and t["core"] is None:
            try:
                det = json.loads(d["detail_json"] or "{}")
            except ValueError:
                det = {}
            t["core"] = {"ok": outcome == "pass", "note": reason or outcome}
            if det.get("claude"):
                t["veto"] = {"ok": False, "note": det["claude"]}
        elif stage in ("executor", "copy") and t["order"] is None:
            t["order"] = {"ok": outcome in ("pass", "bought"), "note": reason or outcome}
    for m in order:
        t = by_mint[m]
        v = votes.get(m)
        if v:
            t["votes"] = {"ok": v["no"] == 0 and v["yes"] >= CONFIG.min_agree,
                          "note": f"{v['yes']}/{v['n']} ja, minimaal {CONFIG.min_agree}" + (f", {v['no']} nee" if v["no"] else "")}
        if t["order"] and t["order"]["ok"]:
            t["core"] = t["core"] or {"ok": True, "note": "kopen"}
            o = orders.get(m)
            if o:
                done = o["status"] in ("filled", "Success", "simulated")
                t["confirmed"] = {"ok": done, "note": o["status"]}
    return [by_mint[m] for m in order]
