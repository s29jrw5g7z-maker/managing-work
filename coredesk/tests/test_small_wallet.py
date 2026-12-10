"""2026-12-10, user: "Zorg dat er vanaf 0.01 sol op de burner Wallet er al coins gekocht worden"."""
from dataclasses import replace

from desk import executor, fastclimb
from desk.config import CONFIG

L = 1_000_000_000


def _cfg(monkeypatch, **kw):
    new = replace(CONFIG, **kw)
    for mod in (executor, fastclimb):
        monkeypatch.setattr(mod, "CONFIG", new)
    return new


def test_snipe_shrinks_to_fit_a_001_sol_wallet(monkeypatch):
    _cfg(monkeypatch, compounder_pct=60.0, compounder_min_sol=0.003, live_sol_reserve=0.004,
         fc_jito_tip_lamports=100_000)
    size = fastclimb.fit_to_wallet(int(0.14 * L), int(0.01 * L))
    # free = 0.01 - 0.004 - 0.0001 = 0.0059; 60% = 0.00354 SOL
    assert size == int(0.0059 * L * 0.6)
    assert size + int(0.004 * L) + 100_000 <= int(0.01 * L)


def test_snipe_keeps_fixed_stake_when_wallet_is_big(monkeypatch):
    _cfg(monkeypatch, compounder_pct=60.0, compounder_min_sol=0.003, live_sol_reserve=0.004)
    assert fastclimb.fit_to_wallet(int(0.14 * L), int(1.0 * L)) == int(0.14 * L)


def test_snipe_skips_below_minimum(monkeypatch):
    _cfg(monkeypatch, compounder_pct=60.0, compounder_min_sol=0.003, live_sol_reserve=0.004)
    assert fastclimb.fit_to_wallet(int(0.14 * L), int(0.006 * L)) == 0


def test_no_compounder_keeps_fixed_stake(monkeypatch):
    _cfg(monkeypatch, compounder_pct=0.0)
    assert fastclimb.fit_to_wallet(int(0.14 * L), int(0.01 * L)) == int(0.14 * L)



def _live_buy_size(monkeypatch, balance_sol, fixed_sol):
    import asyncio
    from desk import rpc, wallet
    from desk.candidate import Candidate
    new = _cfg(monkeypatch, live_trading=True, compounder_pct=60.0, compounder_min_sol=0.003,
               live_sol_reserve=0.004)
    monkeypatch.setattr(type(new), "require_live_prerequisites", lambda self: [])
    monkeypatch.setattr(wallet, "public_key", lambda: "Taker1111")

    async def bal(_):
        return int(balance_sol * L)
    monkeypatch.setattr(rpc, "get_sol_balance", bal)
    seen = {}

    async def fake_live_buy(c, size_lamports, size_sol, taker, agree):
        seen["size"] = size_lamports
        return {"status": "ok"}
    monkeypatch.setattr(executor, "_live_buy", fake_live_buy)
    c = Candidate.__new__(Candidate)
    c.mint, c.symbol, c.price_usd = "Mint1111", "T", 1.0
    asyncio.run(executor.buy(c, size_lamports=int(fixed_sol * L) if fixed_sol else None))
    return seen["size"]


def test_copy_stake_shrinks_to_fit_a_001_sol_wallet(monkeypatch):
    assert _live_buy_size(monkeypatch, 0.01, 0.14) == int(0.006 * L * 0.6)


def test_copy_stake_stays_fixed_in_a_big_wallet(monkeypatch):
    assert _live_buy_size(monkeypatch, 2.0, 0.14) == int(0.14 * L)


def test_desk_uses_compounder_in_a_001_sol_wallet(monkeypatch):
    assert _live_buy_size(monkeypatch, 0.01, None) == int(0.006 * L * 0.6)
