"""The on-chain wallet balance next to the desk's own balance, and the
hourly heartbeat. Fakes only: no network, a throwaway keypair."""
import asyncio
import dataclasses

import pytest
from solders.keypair import Keypair

from desk import loop, rpc, wallet, walletbal

ME = Keypair()


@pytest.fixture
def live(monkeypatch):
    cfg = dataclasses.replace(walletbal.CONFIG, live_trading=True, solana_private_key=str(ME))
    for mod in (walletbal, wallet):
        monkeypatch.setattr(mod, "CONFIG", cfg)
    monkeypatch.setattr(walletbal, "_state", {"sol": None, "ts": None, "error": None, "address": None})
    return cfg


def test_disabled_without_live_mode():
    assert walletbal.view(0.5) == {"enabled": False}


def test_refresh_reads_balance_and_shows_short_address(live, monkeypatch):
    async def fake(owner):
        assert owner == str(ME.pubkey())
        return 516_410_000

    monkeypatch.setattr(rpc, "get_sol_balance", fake)
    asyncio.run(walletbal.refresh())
    v = walletbal.view(0.5)
    assert v["enabled"] and v["ok"]
    assert v["sol"] == pytest.approx(0.51641)
    assert v["drift_sol"] == pytest.approx(0.01641)
    assert v["address"] == f"{str(ME.pubkey())[:4]}…{str(ME.pubkey())[-4:]}"
    assert str(ME) not in str(v)  # the key never reaches the dashboard


def test_failure_keeps_last_value_and_flags_stale(live, monkeypatch):
    async def good(owner):
        return 500_000_000

    async def bad(owner):
        raise rpc.RPCError("RPC getBalance: HTTP 429")

    monkeypatch.setattr(rpc, "get_sol_balance", good)
    asyncio.run(walletbal.refresh())
    monkeypatch.setattr(rpc, "get_sol_balance", bad)
    asyncio.run(walletbal.refresh())
    v = walletbal.view(0.5)
    assert v["sol"] == pytest.approx(0.5)
    assert v["error"] == "RPCError" and not v["ok"]


def test_old_reading_is_not_ok(live, monkeypatch):
    async def good(owner):
        return 500_000_000

    monkeypatch.setattr(rpc, "get_sol_balance", good)
    asyncio.run(walletbal.refresh())
    later = walletbal._state["ts"] + walletbal.STALE_AFTER_SECONDS + 1
    assert not walletbal.view(0.5, now=later)["ok"]


def test_heartbeat_text_has_no_amounts():
    text = loop.heartbeat_text()
    assert "Core Desk leeft nog" in text
    assert "SOL" not in text
