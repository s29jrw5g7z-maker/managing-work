"""Coins are checked in parallel, but buys stay within the kill switches."""
import asyncio
import dataclasses

from conftest import rows
from desk import agents, core, guard, loop
from desk.config import CONFIG


def test_parallel_checks_never_buy_past_max_open(monkeypatch, good):
    async def fake_guard(c):
        await asyncio.sleep(0.01)          # let all checks overlap
        return {"round_trip_loss_pct": 1.0}, [], None

    async def fake_agents(c, ev):
        await asyncio.sleep(0.01)
        return [{"agent": a, "vote": "yes", "note": ""} for a in agents.AGENTS]

    async def fake_decide(c, ev, votes):
        return {"buy": True, "agree": 8, "of": 8, "no": [], "why": "8/8"}

    monkeypatch.setattr(guard, "run", fake_guard)
    monkeypatch.setattr(agents, "run_all", fake_agents)
    monkeypatch.setattr(core, "decide", fake_decide)
    coins = [dataclasses.replace(good, mint=f"MINT{i}", symbol=f"C{i}") for i in range(CONFIG.max_open_positions + 4)]
    asyncio.run(loop.evaluate_many(coins))
    opened = rows("SELECT COUNT(*) FROM positions WHERE status='open'")[0][0]
    assert opened == min(CONFIG.max_open_positions, CONFIG.max_trades_per_hour)
