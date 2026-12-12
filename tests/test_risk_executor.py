import asyncio

import pytest

from grokbot import db
from grokbot.agents import executor, risk
from grokbot.config import CONFIG
from grokbot.sources import dexscreener

from conftest import rows


def set_price(monkeypatch, price):
    async def fake_pairs(mints):
        return [{"baseToken": {"address": m}, "priceUsd": str(price), "liquidity": {"usd": 100_000}}
                for m in mints]
    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", fake_pairs)


def test_position_size_is_8_percent_of_stack():
    expected = CONFIG.stack_size_sol * CONFIG.position_size_pct / 100
    assert executor.position_size_lamports() == int(expected * 1_000_000_000)
    assert CONFIG.position_size_pct == 8.0


def test_paper_buy_opens_position_without_signing(good_candidate):
    result = asyncio.run(executor.buy(good_candidate))
    assert result["status"] == "simulated"
    assert [p["mint"] for p in db.open_positions()] == ["MINT1"]
    assert rows("SELECT side, mode, status FROM orders") == [("buy", "paper", "simulated")]


def test_live_buy_without_key_is_refused(monkeypatch, good_candidate):
    import dataclasses
    live = dataclasses.replace(CONFIG, live_trading=True, solana_private_key=None, jupiter_api_key=None)
    monkeypatch.setattr(executor, "CONFIG", live)
    with pytest.raises(executor.ExecutionRejected):
        asyncio.run(executor.buy(good_candidate))
    assert db.open_positions() == []


def test_stop_loss_closes_at_minus_6(monkeypatch):
    db.open_position("M", "T", 1.00, 0.08)
    set_price(monkeypatch, 0.95)  # -5%: hold
    assert asyncio.run(risk.check_all_positions()) == []
    set_price(monkeypatch, 0.94)  # -6%: exit
    actions = asyncio.run(risk.check_all_positions())
    assert [a["reason"] for a in actions] == ["stop_loss"]
    assert db.open_positions() == []


def test_trailing_stop_arms_after_12_and_fires_6_below_peak(monkeypatch):
    db.open_position("M", "T", 1.00, 0.08)
    set_price(monkeypatch, 1.20)  # +20%, arms trailing, peak 1.20
    assert asyncio.run(risk.check_all_positions()) == []
    set_price(monkeypatch, 1.14)  # -5% from peak: hold
    assert asyncio.run(risk.check_all_positions()) == []
    set_price(monkeypatch, 1.12)  # -6.7% from peak: exit in profit
    actions = asyncio.run(risk.check_all_positions())
    assert [a["reason"] for a in actions] == ["trailing_stop"]
    assert actions[0]["pnl_pct"] == pytest.approx(12.0)


def test_no_trailing_before_plus_12(monkeypatch):
    db.open_position("M", "T", 1.00, 0.08)
    set_price(monkeypatch, 1.10)  # +10%, not armed
    asyncio.run(risk.check_all_positions())
    set_price(monkeypatch, 1.02)  # -7% from peak but trailing not armed and above stop: hold
    assert asyncio.run(risk.check_all_positions()) == []


def test_price_feed_failure_holds_positions(monkeypatch):
    db.open_position("M", "T", 1.00, 0.08)

    async def broken(mints):
        raise RuntimeError("down")
    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", broken)
    assert asyncio.run(risk.check_all_positions()) == []
    assert len(db.open_positions()) == 1


def test_flatten_closes_everything(monkeypatch):
    db.open_position("A", "A", 1.0, 0.08)
    db.open_position("B", "B", 1.0, 0.08)
    set_price(monkeypatch, 1.5)
    actions = asyncio.run(risk.flatten_all())
    assert {a["mint"] for a in actions} == {"A", "B"}
    assert db.open_positions() == []
