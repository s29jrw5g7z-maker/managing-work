import asyncio
import os
import sqlite3
import time

import pytest

from grokbot import costs, db, orchestrator, report
from grokbot.agents import executor, filter as filter_agent, risk
from grokbot.config import CONFIG

from conftest import rows
from test_risk_executor import set_price

RENT, FEE, SLIP = CONFIG.token_account_rent_sol, CONFIG.paper_tx_fee_sol, CONFIG.paper_slippage_pct


def test_paper_buy_records_estimated_costs(good_candidate):
    result = asyncio.run(executor.buy(good_candidate))
    size = result["size_sol"]
    expected = RENT + FEE + size * SLIP / 100
    assert result["estimated_costs_sol"] == pytest.approx(expected)
    assert db.open_positions()[0]["entry_costs_sol"] == pytest.approx(expected)


def test_stop_loss_exit_subtracts_buy_and_sell_costs(monkeypatch, good_candidate):
    good_candidate.price_usd = 1.0
    asyncio.run(executor.buy(good_candidate))
    size = db.open_positions()[0]["size_sol"]
    set_price(monkeypatch, 0.94)
    asyncio.run(risk.check_all_positions())
    gross, cost, net = rows("SELECT gross_pnl_sol, costs_sol, net_pnl_sol FROM exits")[0]
    assert gross == pytest.approx(size * -0.06)
    expected_costs = (RENT + FEE + size * SLIP / 100) + (FEE + size * 0.94 * SLIP / 100)
    assert cost == pytest.approx(expected_costs)
    assert net == pytest.approx(gross - expected_costs)


def test_small_winner_can_be_a_loser_after_costs(monkeypatch, good_candidate):
    # +12% arms the trailing stop, then a 6% drop from the peak exits around +5%.
    good_candidate.price_usd = 1.0
    asyncio.run(executor.buy(good_candidate))
    set_price(monkeypatch, 1.12)
    asyncio.run(risk.check_all_positions())
    set_price(monkeypatch, 1.05)
    asyncio.run(risk.check_all_positions())
    gross, net = rows("SELECT gross_pnl_sol, net_pnl_sol FROM exits")[0]
    assert gross > 0
    assert net < gross


def test_report_counts_and_go_live_bar():
    db.open_position("A", "A", 1.0, 0.08, entry_costs_sol=0.003, mode="paper")
    db.log_exit("A", "trailing_stop", 1.2, 20.0, mode="paper", size_sol=0.08,
                gross_pnl_sol=0.016, costs_sol=0.004, net_pnl_sol=0.012)
    db.log_exit("B", "stop_loss", 0.94, -6.0, mode="paper", size_sol=0.08,
                gross_pnl_sol=-0.0048, costs_sol=0.004, net_pnl_sol=-0.0088)
    db.log_exit("C", "stop_loss", 0.9, -10.0)  # old row without costs
    r = report.build_report()
    assert (r["closed"], r["costed"], r["without_costs"], r["open"]) == (3, 2, 1, 1)
    assert (r["wins"], r["losses"]) == (1, 1)
    assert r["net_sol"] == pytest.approx(0.0032)
    assert r["meets_paper_bar"] is False  # fewer than 50 trades
    text = report.format_report(r)
    assert "NIET gehaald" in text and "nog 48 trades" in text


def test_report_bar_met_with_50_positive_trades():
    for i in range(50):
        db.log_exit(f"M{i}", "trailing_stop", 1.1, 10.0, mode="paper", size_sol=0.08,
                    gross_pnl_sol=0.008, costs_sol=0.004, net_pnl_sol=0.004)
    assert report.build_report()["meets_paper_bar"] is True


def test_old_database_gets_new_columns():
    os.remove(os.environ["DB_PATH"])
    conn = sqlite3.connect(os.environ["DB_PATH"])
    conn.execute("CREATE TABLE exits (id INTEGER PRIMARY KEY, ts REAL NOT NULL, mint TEXT NOT NULL, "
                 "reason TEXT NOT NULL, exit_price_usd REAL, pnl_pct REAL)")
    conn.commit()
    conn.close()
    db.init_db()
    cols = {r[1] for r in rows("PRAGMA table_info(exits)")}
    assert {"net_pnl_sol", "costs_sol", "mode"} <= cols


def count_filter_calls(monkeypatch):
    calls = []

    async def fake_run_safe(candidate):
        calls.append(candidate.mint)
        db.log_decision(candidate.mint, "filter", "error", reason="429")
        return None
    monkeypatch.setattr(filter_agent, "run_safe", fake_run_safe)
    return calls


def test_rejected_token_is_skipped_during_cooldown(monkeypatch, good_candidate):
    calls = count_filter_calls(monkeypatch)
    asyncio.run(orchestrator.evaluate_candidate(good_candidate))
    asyncio.run(orchestrator.evaluate_candidate(good_candidate))
    assert calls == ["MINT1"]


def test_token_is_checked_again_after_cooldown(monkeypatch, good_candidate):
    calls = count_filter_calls(monkeypatch)
    asyncio.run(orchestrator.evaluate_candidate(good_candidate))
    with db.connect() as conn:
        conn.execute("UPDATE decisions SET ts=?", (time.time() - CONFIG.reject_cooldown_seconds - 1,))
    asyncio.run(orchestrator.evaluate_candidate(good_candidate))
    assert calls == ["MINT1", "MINT1"]


def test_held_token_is_not_evaluated_or_bought_again(monkeypatch, good_candidate):
    calls = count_filter_calls(monkeypatch)
    db.open_position("MINT1", "GOOD", 1.0, 0.08)
    asyncio.run(orchestrator.evaluate_candidate(good_candidate))
    assert calls == []
    asyncio.run(orchestrator.maybe_buy(good_candidate))
    assert rows("SELECT reason FROM decisions WHERE stage='executor'") == [("already_open",)]
    assert len(rows("SELECT * FROM orders")) == 0


def test_default_cooldown_is_15_minutes():
    assert CONFIG.reject_cooldown_seconds == 900
    assert costs.buy_costs_sol(0) == pytest.approx(RENT + FEE)


def test_measured_round_trip_raises_paper_slippage(good_candidate):
    result = asyncio.run(executor.buy(good_candidate, round_trip_loss_pct=5.0))
    size = result["size_sol"]
    assert db.open_positions()[0]["slippage_pct"] == pytest.approx(2.5)
    assert result["estimated_costs_sol"] == pytest.approx(RENT + FEE + size * 2.5 / 100)


def test_cheap_round_trip_keeps_the_estimate_as_floor():
    assert costs.slippage_pct(0.4) == pytest.approx(SLIP)
