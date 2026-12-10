"""The dashboard status block (desk/status.py): unknown data stays unknown, the
buy verdict fails closed, brakes report their state, and the per-coin timeline
and position rows read correctly. Read-only code; nothing here trades."""
import dataclasses
import json

from desk import status


def _cfg(monkeypatch, **kw):
    monkeypatch.setattr(status, "CONFIG", dataclasses.replace(status.CONFIG, **kw))


def _brakes(**over):
    kw = dict(paused=False, flatten=False, loss_today=0.0, loss_total=0.0, open_n=0, buys_hour=0,
              wallet_value=0.3, sniper_on=False, sniper_pause=None, free_sol=0.3, next_buy=0.18)
    kw.update(over)
    return {b["name"]: b for b in status.brakes(**kw)}


# freshness / sources -----------------------------------------------------------------------

def test_missing_timestamp_is_unknown_not_fresh():
    assert status.freshness(None, 60) == "onbekend"
    assert status.freshness(10, 60) == "vers"
    assert status.freshness(61, 60) == "oud"


def test_source_rows_mark_stale_and_missing():
    now = 10_000.0
    rows = status.source_rows(now, wallet_ts=now - 500, prices_ts=None, scout_ts=now - 5, copy_ts=0,
                              solprice_ts=now - 60, health=[{"name": "RugCheck", "healthy": False, "fail_n": 3, "ok_n": 0}])
    by = {r["name"]: r for r in rows}
    assert by["Wallet-saldo"]["state"] == "oud" and by["Wallet-saldo"]["age_s"] == 500
    assert by["Koersen open posities"]["state"] == "onbekend" and by["Koersen open posities"]["age_s"] is None
    assert by["Gevolgde wallets (COPY)"]["state"] == "onbekend"   # ts 0 = never read
    assert by["Nieuwe coins (scout)"]["state"] == "vers"
    assert by["RugCheck"]["state"] == "fout"


# next buy / verdict ------------------------------------------------------------------------

def test_next_buy_compounder_and_fixed(monkeypatch):
    _cfg(monkeypatch, compounder_pct=60.0, compounder_min_sol=0.02)
    assert abs(status.next_buy_sol(0.2, 0.14) - 0.12) < 1e-9
    assert status.next_buy_sol(0.03, 0.14) == 0.0          # 0.018 is dust
    assert status.next_buy_sol(None, 0.14) is None         # unknown wallet: unknown size
    _cfg(monkeypatch, compounder_pct=0.0)
    assert status.next_buy_sol(None, 0.14) == 0.14


def test_verdict_fails_closed_on_unknown_wallet_in_live(monkeypatch):
    _cfg(monkeypatch, goal_stop_sol=0.0)
    ok, why = status.buy_verdict(None, True, None, None)
    assert not ok and "onbekend" in why


def test_verdict_kill_reason_wins(monkeypatch):
    _cfg(monkeypatch, goal_stop_sol=0.0)
    ok, why = status.buy_verdict("daglimiet geraakt", True, 1.0, 0.1)
    assert not ok and why == "daglimiet geraakt"


def test_verdict_too_little_sol_and_ok(monkeypatch):
    _cfg(monkeypatch, goal_stop_sol=0.0)
    assert status.buy_verdict(None, True, 0.01, 0.0)[0] is False
    assert status.buy_verdict(None, True, 0.05, 0.1)[0] is False
    assert status.buy_verdict(None, True, 0.3, 0.18)[0] is True
    assert status.buy_verdict(None, False, None, 0.1)[0] is True   # paper needs no wallet


def test_verdict_goal_reached(monkeypatch, tmp_path):
    flag = tmp_path / "GOAL_STOP"
    flag.write_text("0.5600")
    pause = tmp_path / "PAUSE"
    pause.touch()
    _cfg(monkeypatch, goal_stop_sol=0.56, goal_stop_flag_path=str(flag), pause_flag_path=str(pause))
    ok, why = status.buy_verdict(None, True, 0.6, 0.3)
    assert not ok and "doel" in why
    flag.write_text("0.4000")      # flag from an older goal does not count
    assert status.buy_verdict(None, True, 0.6, 0.3)[0] is True


def test_verdict_floor_reached(monkeypatch, tmp_path):
    flag = tmp_path / "FLOOR_STOP"
    flag.write_text("0.1100")
    pause = tmp_path / "PAUSE"
    pause.touch()
    _cfg(monkeypatch, goal_stop_sol=0.0, floor_stop_sol=0.11, floor_stop_flag_path=str(flag),
         pause_flag_path=str(pause))
    ok, why = status.buy_verdict(None, True, 0.6, 0.3)
    assert not ok and "bodem" in why
    names = {b["name"]: b for b in status.brakes(paused=True, flatten=False, loss_today=0.0, loss_total=0.0,
             open_n=0, buys_hour=0, wallet_value=0.1, sniper_on=True, sniper_pause=None,
             free_sol=0.1, next_buy=0.06)}
    assert names["Bodem-stop"]["state"] == status.GERAAKT


# brakes ------------------------------------------------------------------------------------

def test_pause_and_flatten_states():
    b = _brakes()
    assert b["Pauze"]["state"] == "uit" and b["Alles verkopen"]["state"] == "uit"
    b = _brakes(paused=True, flatten=True)
    assert b["Pauze"]["state"] == "geraakt" and b["Pauze"]["label"] == "aan"
    assert b["Alles verkopen"]["state"] == "geraakt" and b["Alles verkopen"]["label"] == "loopt"


def test_loss_limits(monkeypatch):
    _cfg(monkeypatch, stack_size_sol=0.7, daily_loss_limit_pct=80.0, total_loss_limit_pct=0.0)
    b = _brakes(loss_today=0.6)
    assert b["Daglimiet"]["state"] == "geraakt"          # 0.6 >= 0.56
    assert b["Totaalverlies-rem"]["state"] == "uit"      # 0 = switched off by the user
    b = _brakes(loss_today=None)
    assert b["Daglimiet"]["state"] == "onbekend"


def test_open_buys_sniper_and_balance(monkeypatch):
    _cfg(monkeypatch, max_open_positions=2, max_trades_per_hour=6, goal_stop_sol=0.0)
    b = _brakes(open_n=2, buys_hour=None, sniper_on=True, sniper_pause="3 verliezers: pauze tot 01:10",
                free_sol=None)
    assert b["Max open"]["state"] == "geraakt"
    assert b["Buys per uur"]["state"] == "onbekend"
    assert b["Sniper"]["state"] == "geraakt"
    assert b["Saldo voor een koop"]["state"] == "onbekend"
    assert b["Doel-stop"]["state"] == "uit"
    b = _brakes(free_sol=0.1, next_buy=0.0)
    assert b["Saldo voor een koop"]["state"] == "geraakt"


# positions ---------------------------------------------------------------------------------

def _pos(**kw):
    row = {"mint": "M1", "symbol": "AAA", "size_sol": 0.12, "entry_ts": 100.0, "entry_price_usd": 1.0,
           "last_price_usd": 1.2, "mode": "dex", "agree": 5, "trailing_armed": 0, "peak_price_usd": 1.2}
    row.update(kw)
    return row


def test_position_with_partial_sale_and_stale_quote(monkeypatch):
    rows = status.position_rows([_pos()], {"M1": {"side": "sell", "status": "filled", "ts": 150.0}},
                                {"M1": 0.018}, {"M1": 140.0}, now=200.0)
    r = rows[0]
    assert r["source"] == "bot" and r["quote_age_s"] == 60
    assert abs(r["open_pct"] - 20.0) < 1e-9 and abs(r["open_sol_est"] - 0.024) < 1e-9
    assert r["realised_sol"] == 0.018       # half-sale kept apart from the open estimate
    assert r["order"]["side"] == "sell"


def test_position_unknowns_stay_unknown():
    r = status.position_rows([_pos(last_price_usd=None, entry_price_usd=None, agree=0)], {}, {}, {}, now=1.0)[0]
    assert r["source"] == "kopie"
    assert r["open_pct"] is None and r["open_sol_est"] is None and r["quote_age_s"] is None
    assert r["stop"].startswith("onbekend") and "stop_price" not in r


def test_sniper_position_has_own_stop():
    r = status.position_rows([_pos(mode="pump")], {}, {}, {"M1": 1.0}, now=5.0)[0]
    assert r["source"] == "sniper" and r["quote_age_s"] is None and "sniper" in r["stop"]


def test_armed_trail_raises_stop_price(monkeypatch):
    from desk import risk
    monkeypatch.setattr(risk, "CONFIG", dataclasses.replace(risk.CONFIG, risk_profile="video",
                                                            trailing_stop_pct=12.0, trailing_trigger_pct=12.0))
    _cfg(monkeypatch, stop_loss_pct=-18.0)
    r = status.position_rows([_pos(trailing_armed=1, peak_price_usd=1.5)], {}, {}, {}, now=1.0)[0]
    assert abs(r["stop_price"] - 1.32) < 1e-9 and "trail" in r["stop"]


# timeline ----------------------------------------------------------------------------------

def _d(ts, mint, stage, outcome, reason="", detail=None):
    return {"ts": ts, "mint": mint, "stage": stage, "outcome": outcome, "reason": reason,
            "detail_json": json.dumps(detail or {})}


def test_timeline_bought_coin_runs_to_confirmed(monkeypatch):
    _cfg(monkeypatch, min_agree=5)
    decs = [_d(30, "A", "executor", "bought", "gekocht"), _d(10, "A", "guard", "pass")]
    t = status.timeline(decs, {"A": {"yes": 6, "no": 0, "n": 8}}, {"A": {"status": "filled"}}, {"A": "AAA"})[0]
    assert t["symbol"] == "AAA" and t["found"]["ok"] and t["guard"]["ok"]
    assert t["votes"]["ok"] and "6/8" in t["votes"]["note"]
    assert t["core"]["ok"] and t["order"]["ok"] and t["confirmed"]["ok"]
    assert t["veto"] is None          # Claude did not veto


def test_timeline_guard_reject_leaves_later_stages_empty():
    t = status.timeline([_d(10, "B", "guard", "reject", "liquiditeit $20k < $60k")], {}, {}, {})[0]
    assert t["guard"] == {"ok": False, "note": "liquiditeit $20k < $60k"}
    assert all(t[k] is None for k in ("votes", "core", "veto", "order", "confirmed"))
    assert t["symbol"] == "B"        # no symbol known: short mint


def test_timeline_core_no_with_claude_veto(monkeypatch):
    _cfg(monkeypatch, min_agree=5)
    decs = [_d(20, "C", "core", "reject", "Claude veto", {"claude": "dev dumpt"}), _d(10, "C", "guard", "pass")]
    t = status.timeline(decs, {"C": {"yes": 5, "no": 1, "n": 8}}, {}, {})[0]
    assert t["votes"]["ok"] is False and "1 nee" in t["votes"]["note"]
    assert t["core"]["ok"] is False and t["veto"] == {"ok": False, "note": "dev dumpt"}
    assert t["order"] is None and t["confirmed"] is None


def test_timeline_unconfirmed_order_and_bad_json():
    decs = [_d(20, "D", "executor", "bought"), {"ts": 15, "mint": "D", "stage": "core", "outcome": "pass",
                                               "reason": "", "detail_json": "{kapot"}]
    t = status.timeline(decs, {}, {"D": {"status": "sent"}}, {})[0]
    assert t["order"]["ok"] and t["confirmed"] == {"ok": False, "note": "sent"}


def test_timeline_empty():
    assert status.timeline([], {}, {}, {}) == []


def test_floor_flag_without_pause_does_not_block(monkeypatch, tmp_path):
    flag = tmp_path / "FLOOR_STOP"
    flag.write_text("0.1100")
    _cfg(monkeypatch, goal_stop_sol=0.0, floor_stop_sol=0.11, floor_stop_flag_path=str(flag),
         pause_flag_path=str(tmp_path / "PAUSE"))           # the user lifted the pause
    assert status.buy_verdict(None, True, 0.09, 0.05)[0] is True
    names = {b["name"]: b for b in status.brakes(paused=False, flatten=False, loss_today=0.0, loss_total=0.0,
             open_n=0, buys_hour=0, wallet_value=0.109, sniper_on=True, sniper_pause=None,
             free_sol=0.09, next_buy=0.05)}
    assert names["Bodem-stop"]["state"] == status.UIT and "niet opnieuw" in names["Bodem-stop"]["detail"]
