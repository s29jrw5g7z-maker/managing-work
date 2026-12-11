"""2026-12-11 00:22: a +902727% price for a fresh copy made the wallet "worth" 522 SOL,
the goal stop sold everything and paused. A glitch price can no longer trip a goal,
set a peak or count for more than 20x what was paid."""
import asyncio
import dataclasses
import os
import time

from desk import db, loop, risk, walletbal


def _open(mint="TWO", size=0.0587, entry=1.0, last=None):
    db.open_position(mint, mint, entry, size, mode="live")
    if last is not None:
        with db.connect() as conn:
            conn.execute("UPDATE positions SET last_price_usd=? WHERE mint=?", (last, mint))


def test_open_value_is_capped_at_20x():
    _open(last=9027.0)
    assert abs(walletbal.open_value_sol() - 0.0587 * walletbal.MAX_VALUE_MULT) < 1e-9


def test_glitch_cannot_trip_goal_stop(monkeypatch, tmp_path):
    from desk import config
    cfg = dataclasses.replace(walletbal.CONFIG, goal_stop_sol=6.0, goal_stop_flag_path=str(tmp_path / "GOAL"))
    monkeypatch.setattr(walletbal, "CONFIG", cfg)
    _open(last=9027.0)
    monkeypatch.setitem(walletbal._state, "sol", 0.04)
    monkeypatch.setitem(walletbal._state, "tokens_sol", None)
    assert walletbal.check_goal_stop() is False                        # 0.04 + 0.0587 x 100 < 6.0
    assert not os.path.exists(cfg.pause_flag_path)


def test_token_value_capped_per_mint(monkeypatch):
    from desk import rpc, solprice
    from desk.sources import dexscreener
    _open(mint="TWO", size=0.05)

    async def accounts(owner):
        return [{"mint": "TWO", "ui": 1000.0}, {"mint": "DUST", "ui": 5.0}]

    async def pairs(mints, max_age=30.0):
        return [{"baseToken": {"address": "TWO"}, "priceUsd": "100000", "liquidity": {"usd": 1}},
                {"baseToken": {"address": "DUST"}, "priceUsd": "50", "liquidity": {"usd": 1}}]
    monkeypatch.setattr(rpc, "get_token_accounts", accounts)
    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", pairs)
    monkeypatch.setattr(dexscreener, "best_pair_for_mint",
                        lambda ps, m: next(p for p in ps if p["baseToken"]["address"] == m))
    monkeypatch.setattr(solprice, "usd", lambda now=None: 50.0)
    value, n = asyncio.run(walletbal.tokens_value_sol("W"))
    assert n == 2 and abs(value - (0.05 * walletbal.MAX_VALUE_MULT + walletbal.LEFTOVER_CAP_SOL)) < 1e-9


def test_risk_skips_impossible_price(monkeypatch):
    _open(entry=1.0)

    async def prices(mints):
        return None, {"TWO": 9028.0}
    monkeypatch.setattr(risk, "_fetch_prices", prices)
    assert asyncio.run(risk.check_all()) == []
    pos = db.open_positions()[0]
    assert (pos["peak_price_usd"] or 1.0) < 100                         # no impossible peak stored


def test_old_goal_flags_are_reset_new_ones_stay(monkeypatch, tmp_path):
    goal, wgoal = tmp_path / "GOAL", tmp_path / "WGOAL"
    goal.write_text("0.2200")
    wgoal.write_text("500")
    old = time.time() - 3600
    os.utime(goal, (old, old))
    cfg = dataclasses.replace(loop.CONFIG, goal_stop_flag_path=str(goal), wallet_goal_flag_path=str(wgoal),
                              reset_goal_flags_before=time.time() - 60)
    monkeypatch.setattr(loop, "CONFIG", cfg)
    assert loop.reset_old_goal_flags() == 1
    assert not goal.exists() and wgoal.exists()


def test_real_20x_is_not_a_glitch(monkeypatch):
    _open(entry=1.0)

    async def prices(mints):
        return None, {"TWO": 20.0}
    monkeypatch.setattr(risk, "_fetch_prices", prices)
    asyncio.run(risk.check_all())
    assert db.open_positions()[0]["peak_price_usd"] == 20.0           # the user's goal: a 20x is tracked
