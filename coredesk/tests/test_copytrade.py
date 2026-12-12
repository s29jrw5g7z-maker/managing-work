"""Copy-mirror: a followed wallet's fresh buy is copied at a fixed small
stake after only the basic check; every failure means no buy."""
import asyncio
import dataclasses
import time

import pytest

from desk import copytrade, db, guard, loop, risk
from desk.config import CONFIG

MEME = "Meme1111111111111111111111111111111111pump"
W = "Wallet1111111111111111111111111111111111111"


MARKET = {"vol": {"h1": 250_000.0, "m5": 20_000.0}, "liq": 60_000.0}


@pytest.fixture
def priced(monkeypatch):
    async def price(mint):
        return 0.0001
    monkeypatch.setattr(risk, "current_price", price)

    async def pairs(mints):
        return [{"baseToken": {"address": m}, "volume": dict(MARKET["vol"]), "liquidity": {"usd": MARKET["liq"]}}
                for m in mints]
    monkeypatch.setattr(copytrade.dexscreener, "get_pairs_for_mints", pairs)
    MARKET.update(vol={"h1": 250_000.0, "m5": 20_000.0}, liq=60_000.0)


def cfg(monkeypatch, **kw):
    new = dataclasses.replace(CONFIG, **kw)
    for mod in (copytrade, guard, loop):
        monkeypatch.setattr(mod, "CONFIG", new)


def run(buy, now=None):
    return asyncio.run(copytrade.mirror(W, buy, "slingoor", "MEME", now))


def fresh(age=10, sol=1.0):
    return {"ts": time.time() - age, "mint": MEME, "sol": sol}


def test_fresh_buy_is_copied_at_the_fixed_stake(fakes, priced):
    out = run(fresh())
    assert out["outcome"] == "bought"
    pos = db.open_positions()
    assert len(pos) == 1 and pos[0]["mint"] == MEME
    assert pos[0]["size_sol"] == pytest.approx(CONFIG.copy_mirror_sol)   # 0.05, not the desk's 20%
    assert pos[0]["entry_price_usd"] == pytest.approx(0.0001)


def test_stake_never_above_the_desk_position(fakes, priced, monkeypatch):
    cfg(monkeypatch, copy_mirror_sol=5.0)
    assert copytrade.size_lamports() == copytrade.guard.position_size_lamports()


def test_late_copy_is_skipped(fakes, priced):
    out = run(fresh(age=CONFIG.copy_mirror_max_age_s + 5))
    assert out["outcome"] == "skip" and not db.open_positions()


def test_live_freeze_authority_blocks(fakes, priced):
    fakes["auth"] = {"freeze_authority": "EVIL"}
    out = run(fresh())
    assert out["outcome"] == "reject" and "freeze_authority_live" in out["why"]
    assert not db.open_positions()


def test_rpc_error_blocks(fakes, priced):
    fakes["rpc_error"] = RuntimeError("429")
    assert run(fresh())["outcome"] == "error"
    assert not db.open_positions()


def test_no_sell_route_blocks(fakes, priced):
    fakes["quotes"] = [{"outAmount": "5000000", "routePlan": [{}]}, {"outAmount": "0", "routePlan": []}]
    out = run(fresh())
    assert out["outcome"] == "reject" and "no_sell_route" in out["why"]


def test_expensive_round_trip_blocks(fakes, priced):
    size = copytrade.size_lamports()
    fakes["quotes"] = [{"outAmount": "5000000", "routePlan": [{}]},
                       {"outAmount": str(int(size * 0.85)), "routePlan": [{}]}]   # loses 15%
    out = run(fresh())
    assert out["outcome"] == "reject" and "round_trip_loss" in out["why"]


def test_round_trip_within_copy_cap_passes(fakes, priced):
    size = copytrade.size_lamports()
    fakes["quotes"] = [{"outAmount": "5000000", "routePlan": [{}]},
                       {"outAmount": str(int(size * 0.94)), "routePlan": [{}]}]   # 6%: above the desk's 3%, under 10%
    assert run(fresh())["outcome"] == "bought"


def test_no_price_blocks(fakes, monkeypatch):
    async def none(mint):
        return None
    monkeypatch.setattr(risk, "current_price", none)
    assert run(fresh())["outcome"] == "reject"
    assert not db.open_positions()


def test_kill_switch_blocks(fakes, priced, monkeypatch):
    cfg(monkeypatch, max_open_positions=0)
    out = run(fresh())
    assert out["outcome"] == "blocked" and not db.open_positions()


def test_already_open_is_skipped(fakes, priced):
    assert run(fresh())["outcome"] == "bought"
    assert run(fresh())["outcome"] == "skip"
    assert len(db.open_positions()) == 1


def test_off_when_zero(fakes, priced, monkeypatch):
    cfg(monkeypatch, copy_mirror_sol=0.0)
    assert run(fresh())["outcome"] == "off" and not db.open_positions()


# ---- 2026-12-09 16:10, user: "Moet altijd gewoon veel volume hebben en anders er niet in"
def test_low_hour_volume_is_not_copied(fakes, priced):
    MARKET["vol"]["h1"] = 63_000.0   # Pumpball: -7.4%
    out = run(fresh())
    assert out["outcome"] == "reject" and "1 uur" in out["why"] and not db.open_positions()


def test_quiet_last_five_minutes_is_not_copied(fakes, priced):
    MARKET["vol"]["m5"] = 2_000.0
    out = run(fresh())
    assert out["outcome"] == "reject" and "5 min" in out["why"]


def test_thin_pool_is_not_copied(fakes, priced):
    MARKET["liq"] = 7_000.0          # PQC: $170k volume but a $7k pool, -16.6% in 22 s
    out = run(fresh())
    assert out["outcome"] == "reject" and "liquiditeit" in out["why"]


def test_missing_volume_is_a_no(fakes, priced):
    MARKET["vol"] = {"h24": 1_000_000.0}
    assert run(fresh())["outcome"] == "reject" and not db.open_positions()


def test_dexscreener_error_is_a_no(fakes, priced, monkeypatch):
    async def boom(mints):
        raise RuntimeError("429")
    monkeypatch.setattr(copytrade.dexscreener, "get_pairs_for_mints", boom)
    assert run(fresh())["outcome"] == "error" and not db.open_positions()
