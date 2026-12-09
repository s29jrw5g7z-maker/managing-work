import asyncio
import dataclasses
import json
import time

import pytest

from conftest import rows
from desk import agents, dashboard, db, loop, report, risk
from desk.config import CONFIG


def test_evaluate_buys_good_coin_in_paper(fakes, good):
    r = asyncio.run(loop.evaluate(good))
    assert r["outcome"] == "bought"
    pos = db.open_positions()
    assert len(pos) == 1 and pos[0]["mode"] == "paper" and pos[0]["agree"] == 4
    assert pos[0]["size_sol"] == pytest.approx(0.08)
    # 2.5% round trip -> 1.25% per side, above the 1% estimate
    assert pos[0]["slippage_pct"] == pytest.approx(1.25)
    assert rows("SELECT status FROM orders") == [("simulated",)]
    kinds = [k for (k,) in rows("SELECT kind FROM events ORDER BY id")]
    assert kinds == ["checking", "card", "buy"]


def test_dry_run_never_buys(fakes, good):
    assert asyncio.run(loop.evaluate(good, dry_run=True))["outcome"] == "would_buy"
    assert db.open_positions() == [] and rows("SELECT * FROM orders") == []


def test_guard_reject_shows_reason_on_card(fakes, good):
    fakes["dev_balance"] = 10**8
    r = asyncio.run(loop.evaluate(good))
    assert r["outcome"] == "reject"
    data = json.loads(rows("SELECT data_json FROM events WHERE kind='card'")[0][0])
    assert data["steps"][-1].startswith("Afgewezen: dev_holder_pct")


def test_cooldown_and_open_skip(fakes, good):
    assert not loop.skip("MINT1")
    asyncio.run(loop.evaluate(good))
    assert loop.skip("MINT1")


def test_kill_switches(fakes, good):
    for i in range(CONFIG.max_open_positions):
        db.open_position(f"M{i}", "X", 1.0, 0.08)
    r = asyncio.run(loop.evaluate(good))
    assert r["outcome"] == "blocked" and "open posities" in r["why"]


def test_daily_loss_counts_after_costs(fakes, good):
    # -0.19 SOL gross is above the -0.20 limit, but the costs push it over.
    db.log_exit("X", "X", "stop_loss", 1.0, -6, mode="paper", size_sol=0.08, gross_pnl_sol=-0.19,
                costs_sol=0.02, net_pnl_sol=-0.21)
    assert "daglimiet" in loop.kill_switch()


def test_buys_per_hour(fakes, good):
    for i in range(CONFIG.max_trades_per_hour):
        db.log_order(f"M{i}", "buy", "paper", 0.08, 1.0, 300, None, "simulated")
    assert "buys per uur" in loop.kill_switch()


@pytest.mark.parametrize("entry, peak, price, armed, expect", [
    (1.0, 1.0, 0.94, False, ("stop_loss", False)),
    (1.0, 1.0, 1.12, False, (None, False)),              # +12%: no trail yet, hold
    (1.0, 1.60, 1.20, False, (None, False)),             # +60% peak dipping to +20%: still hold
    (1.0, 1.0, 2.00, False, (None, True)),               # doubled: trail arms
    (1.0, 2.00, 1.51, True, (None, True)),               # +100% peak: 25% trail, never below +50%
    (1.0, 2.00, 1.50, True, ("trailing_stop", True)),
    (1.0, 2.60, 2.09, True, (None, True)),               # +160% peak: 20% trail
    (1.0, 2.60, 2.08, True, ("trailing_stop", True)),
    (1.0, 2.50, 2.01, True, (None, True)),               # +150% peak: never below +100%
    (1.0, 2.50, 2.00, True, ("trailing_stop", True)),
])
def test_exit_rules(entry, peak, price, armed, expect):
    assert risk.exit_reason(entry, peak, price, armed) == expect


def test_paper_exit_subtracts_costs(fakes, good, monkeypatch):
    asyncio.run(loop.evaluate(good))

    async def price(mints):
        return [{"baseToken": {"address": "MINT1"}, "priceUsd": "0.0093", "liquidity": {"usd": 1}}]

    monkeypatch.setattr(risk.dexscreener, "get_pairs_for_mints", price)
    acts = asyncio.run(risk.check_all())
    assert acts[0]["reason"] == "stop_loss"
    gross, costs, net = rows("SELECT gross_pnl_sol, costs_sol, net_pnl_sol FROM exits")[0]
    assert gross == pytest.approx(-0.0056) and costs > 0.002 and net == pytest.approx(gross - costs)
    assert db.open_positions() == []
    r = report.build()
    assert r["closed"] == 1 and r["losses"] == 1 and r["net_sol"] == pytest.approx(net)
    assert "Paper-test nog niet gehaald" in report.format_text(r)


def test_dashboard_state_has_no_secrets(fakes, good, monkeypatch):
    secret_cfg = dataclasses.replace(CONFIG, anthropic_api_key="sk-ant-SECRET", solana_private_key="PRIVSECRET",
                                     jupiter_api_key="JUPSECRET",
                                     solana_rpc_url="https://mainnet.helius-rpc.com/?api-key=RPCSECRET")
    monkeypatch.setattr(dashboard, "CONFIG", secret_cfg)
    asyncio.run(loop.evaluate(good))
    st = dashboard.build_state()
    blob = json.dumps(st, default=str)
    for s in ("SECRET", "helius-rpc"):
        assert s not in blob
    conn = {c["name"]: c["ok"] for c in st["connections"]}
    assert conn["Eigen Solana RPC (bv. Helius)"] and conn["Anthropic API key (Claude veto)"]
    assert st["latest"]["result"] == "bought" and len(st["agents"]) == 8
    assert st["open"][0]["symbol"] == "GOOD"


def test_dashboard_page_never_uses_innerhtml():
    page = dashboard.PAGE.read_text()
    assert "innerHTML" not in page and "insertAdjacentHTML" not in page and "document.write" not in page


def test_exit_price_takes_the_lower_source():
    assert risk.exit_price({"priceUsd": "1.00"}, 0.93) == 0.93      # Jupiter saw the drop first
    assert risk.exit_price({"priceUsd": "0.90"}, 0.95) == 0.90
    assert risk.exit_price(None, 0.95) == 0.95                      # one source is enough
    assert risk.exit_price({"priceUsd": "1.1"}, None) == 1.1
    assert risk.exit_price({"priceUsd": "bad"}, None) is None and risk.exit_price(None, None) is None


def test_stop_fires_on_jupiter_price_while_dexscreener_lags(monkeypatch):
    import asyncio
    from desk import jupiter
    db.open_position("LagMint", "LAG", 1.0, 0.1, mode="paper")

    async def dex(mints):
        return [{"baseToken": {"address": "LagMint"}, "priceUsd": "0.99", "liquidity": {"usd": 50000}}]

    async def jup(mints):
        return {"LagMint": 0.92}
    monkeypatch.setattr(risk.dexscreener, "get_pairs_for_mints", dex)
    monkeypatch.setattr(jupiter, "get_prices", jup)
    actions = asyncio.run(risk.check_all())
    assert actions and actions[0]["reason"] == "stop_loss" and round(actions[0]["pnl_pct"], 1) == -8.0


async def _evaluate_and_watch(c):
    r = await loop.evaluate(c)
    await asyncio.gather(*list(loop._watch_tasks))
    return r


def test_rejected_coin_still_goes_through_all_8_agents(fakes, good):
    # 2026-12-09, user: "Zorg dat de coin door alle 8 agents gaat"; votes only, never a buy
    fakes["dev_balance"] = 10**8
    loop._last_watch[0] = 0.0
    r = asyncio.run(_evaluate_and_watch(good))
    assert r["outcome"] == "reject"
    agents_voted = {a for (a,) in rows("SELECT agent FROM votes WHERE mint='MINT1'")}
    assert agents_voted == set(agents.AGENTS) and len(agents_voted) == 8
    cards = rows("SELECT text, data_json FROM events WHERE kind='card' ORDER BY id")
    assert [t for t, _ in cards] == ["reject", "watched"]
    assert json.loads(cards[1][1])["steps"][-1] == "Geen koop: het filter wees deze coin af"
    assert db.open_positions() == [] and rows("SELECT * FROM orders") == []


def test_thin_market_rejects_are_sampled(fakes, good):
    good.liquidity_usd = 1000.0           # first market step: min_liquidity
    loop._last_watch[0] = 0.0
    asyncio.run(_evaluate_and_watch(good))
    assert rows("SELECT COUNT(DISTINCT agent) FROM votes")[0][0] == 8
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM votes"); conn.execute("DELETE FROM decisions")
    asyncio.run(_evaluate_and_watch(good))   # within WATCH_EVERY_SECONDS: no second look
    assert rows("SELECT COUNT(*) FROM votes")[0][0] == 0


def test_watch_evidence_from_rugcheck(fakes, good):
    from conftest import report as rc_report
    rep = rc_report(totalHolders=900, creatorBalance=20_000_000, token={"supply": 1_000_000_000})
    rep["topHolders"] = [{"address": "H1", "owner": "O1", "pct": 4.0}, {"address": "H2", "owner": "O2", "pct": 3.0}]

    async def fake(_):
        return rep
    import desk.guard as g
    orig = g.rugcheck.get_report
    g.rugcheck.get_report = fake
    try:
        ev = asyncio.run(g.watch_evidence(good))
    finally:
        g.rugcheck.get_report = orig
    assert ev["largest_holder_pct"] == 4.0 and ev["top10_pct"] == 7.0 and ev["dev_pct"] == pytest.approx(2.0)
