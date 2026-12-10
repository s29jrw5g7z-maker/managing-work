"""Compounder sizing, the video risk profile and the goal stop (2026-12-09,
user chose "Precies als de video")."""
import dataclasses

from desk import executor, risk, walletbal


def _cfg(monkeypatch, module, **kw):
    monkeypatch.setattr(module, "CONFIG", dataclasses.replace(module.CONFIG, **kw))


def test_compounder_takes_60pct_of_free_sol(monkeypatch):
    _cfg(monkeypatch, executor, compounder_pct=60.0, compounder_min_sol=0.02)
    assert executor.compounder_size(int(0.19 * 1e9)) == int(0.19 * 1e9 * 0.6)


def test_compounder_refuses_dust(monkeypatch):
    _cfg(monkeypatch, executor, compounder_pct=60.0, compounder_min_sol=0.02)
    assert executor.compounder_size(int(0.02 * 1e9)) == 0
    assert executor.compounder_size(-5) == 0


def test_video_profile_stop_and_trail(monkeypatch):
    _cfg(monkeypatch, risk, risk_profile="video", stop_loss_pct=-18.0,
         trailing_trigger_pct=12.0, trailing_stop_pct=12.0)
    # -10%: the -18% stop has not hit
    assert risk.exit_reason(1.0, 1.0, 0.90, False) == (None, False)
    assert risk.exit_reason(1.0, 1.0, 0.81, False)[0] == "stop_loss"
    # +12% peak arms the trail; 12% under a +40% peak sells
    assert risk.exit_reason(1.0, 1.12, 1.12, False) == (None, True)
    assert risk.exit_reason(1.0, 1.40, 1.40 * 0.87, True)[0] == "trailing_stop"
    assert risk.exit_reason(1.0, 1.40, 1.40 * 0.90, True)[0] is None


def test_default_profile_keeps_desk_tiers(monkeypatch):
    _cfg(monkeypatch, risk, risk_profile="", stop_loss_pct=-6.0)
    assert risk.exit_reason(1.0, 1.20, 1.20, False) == (None, False)  # arms only from +100%
    assert risk.trailing_stop_price(1.0, 2.0) == max(2.0 * 0.75, 1.5)


def test_goal_stop_pauses_and_flattens_once(monkeypatch, tmp_path):
    _cfg(monkeypatch, walletbal, goal_stop_sol=0.56, goal_stop_flag_path=str(tmp_path / "GOAL_STOP"),
         pause_flag_path=str(tmp_path / "PAUSE"), flatten_flag_path=str(tmp_path / "FLATTEN"))
    monkeypatch.setitem(walletbal._state, "sol", 0.50)
    monkeypatch.setitem(walletbal._state, "tokens_sol", 0.0)
    assert walletbal.check_goal_stop() is False
    monkeypatch.setitem(walletbal._state, "tokens_sol", 0.07)
    assert walletbal.check_goal_stop() is True
    assert (tmp_path / "PAUSE").exists() and (tmp_path / "FLATTEN").exists()
    (tmp_path / "PAUSE").unlink()
    assert walletbal.check_goal_stop() is False   # same goal: never again
    assert not (tmp_path / "PAUSE").exists()


def test_goal_stop_off_by_default(monkeypatch, tmp_path):
    _cfg(monkeypatch, walletbal, goal_stop_sol=0.0, pause_flag_path=str(tmp_path / "PAUSE"))
    monkeypatch.setitem(walletbal._state, "sol", 99.0)
    assert walletbal.check_goal_stop() is False


def test_bot_kocht_mee_only_for_this_buy():
    from desk import dashboard
    pos = [{"mint": "MAXX", "entry_ts": 1000.0}]
    assert dashboard.copied_this_buy({"mint": "MAXX", "ts": 900.0}, pos) is True
    assert dashboard.copied_this_buy({"mint": "MAXX", "ts": 5000.0}, pos) is False   # bought hours earlier
    assert dashboard.copied_this_buy({"mint": "OTHER", "ts": 900.0}, pos) is False


def _floor(monkeypatch, tmp_path, floor=0.11):
    _cfg(monkeypatch, walletbal, floor_stop_sol=floor, floor_stop_flag_path=str(tmp_path / "FLOOR_STOP"),
         pause_flag_path=str(tmp_path / "PAUSE"), flatten_flag_path=str(tmp_path / "FLATTEN"))
    monkeypatch.setattr(walletbal, "open_value_sol", lambda: 0.0)
    monkeypatch.setitem(walletbal._state, "error", None)


def test_floor_stop_pauses_and_flattens_once(monkeypatch, tmp_path):
    """User 2026-12-10: "Helft van balans is gelijk stoppen"."""
    _floor(monkeypatch, tmp_path)
    monkeypatch.setitem(walletbal._state, "sol", 0.05)
    monkeypatch.setitem(walletbal._state, "tokens_sol", 0.17)
    assert walletbal.check_floor_stop() is False
    monkeypatch.setitem(walletbal._state, "tokens_sol", 0.06)
    assert walletbal.check_floor_stop() is True
    assert (tmp_path / "PAUSE").exists() and (tmp_path / "FLATTEN").exists()
    (tmp_path / "PAUSE").unlink()
    assert walletbal.check_floor_stop() is False   # same floor: never again
    assert not (tmp_path / "PAUSE").exists()


def test_floor_stop_ignores_a_missing_price(monkeypatch, tmp_path):
    """DexScreener missing a coin (tokens 0) must not stop the bot while the risk loop
    still prices the open positions above the floor."""
    _floor(monkeypatch, tmp_path)
    monkeypatch.setattr(walletbal, "open_value_sol", lambda: 0.16)
    monkeypatch.setitem(walletbal._state, "sol", 0.05)
    monkeypatch.setitem(walletbal._state, "tokens_sol", 0.0)
    assert walletbal.check_floor_stop() is False


def test_floor_stop_needs_a_fresh_read_and_is_off_by_default(monkeypatch, tmp_path):
    _floor(monkeypatch, tmp_path)
    monkeypatch.setitem(walletbal._state, "sol", 0.01)
    monkeypatch.setitem(walletbal._state, "tokens_sol", 0.0)
    monkeypatch.setitem(walletbal._state, "error", "RPCError")
    assert walletbal.check_floor_stop() is False
    _floor(monkeypatch, tmp_path, floor=0.0)
    assert walletbal.check_floor_stop() is False
    assert not (tmp_path / "PAUSE").exists()
