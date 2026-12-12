"""What rejected coins did afterwards. Fakes only, no network."""
import asyncio
import time

from desk import db, shadow
from desk.sources import dexscreener


def test_reason_codes():
    assert shadow.reason_code("single_holder: largest holder 34.0%") == "single_holder"
    assert shadow.reason_code("nee van WHALE, DEV") == "nee van WHALE"
    assert shadow.reason_code("2/8 eens, minimaal 4") == "te_weinig_agents"
    assert shadow.reason_code("") == "onbekend"


def test_record_needs_a_price_and_dedupes(good):
    good.price_usd = None
    shadow.record(good, "min_liquidity: x")
    assert db.shadow_due(-10) == []
    good.price_usd = 0.01
    shadow.record(good, "min_liquidity: x")
    shadow.record(good, "min_liquidity: x")
    assert len(db.shadow_due(-10)) == 1


def test_resolve_measures_change_and_leaves_young_rows(good, monkeypatch):
    good.price_usd = 1.0
    shadow.record(good, "lp_not_locked: 10%")
    assert asyncio.run(shadow.resolve_once()) == 0  # too young, no fetch at all

    with db.connect() as conn:
        conn.execute("UPDATE shadow SET ts=?", (time.time() - shadow.HORIZON_SECONDS - 5,))

    async def fake(mints):
        return [{"baseToken": {"address": good.mint}, "priceUsd": "3.0", "liquidity": {"usd": 5}}]

    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", fake)
    assert asyncio.run(shadow.resolve_once()) == 1
    with db.connect() as conn:
        row = conn.execute("SELECT change_pct, resolved_ts FROM shadow").fetchone()
    assert row[0] == 200.0 and row[1]


def test_vanished_coin_is_given_up_after_a_day(good, monkeypatch):
    good.price_usd = 1.0
    shadow.record(good, "rugged: x")
    with db.connect() as conn:
        conn.execute("UPDATE shadow SET ts=?", (time.time() - shadow.GIVE_UP_SECONDS - 5,))

    async def none(mints):
        return []

    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", none)
    assert asyncio.run(shadow.resolve_once()) == 1
    with db.connect() as conn:
        assert conn.execute("SELECT change_pct, resolved_ts FROM shadow").fetchone()[0] is None


def test_price_fetch_failure_changes_nothing(good, monkeypatch):
    good.price_usd = 1.0
    shadow.record(good, "x")
    with db.connect() as conn:
        conn.execute("UPDATE shadow SET ts=?", (time.time() - shadow.HORIZON_SECONDS - 5,))

    async def boom(mints):
        raise RuntimeError("down")

    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", boom)
    assert asyncio.run(shadow.resolve_once()) == 0
    assert len(db.shadow_due(0)) == 1


def test_summarize():
    rows = [{"reason": "a", "resolved_ts": 1, "change_pct": 80.0},
            {"reason": "a", "resolved_ts": 1, "change_pct": -90.0},
            {"reason": "a", "resolved_ts": 1, "change_pct": None},
            {"reason": "a", "resolved_ts": None, "change_pct": None},  # still open: not counted
            {"reason": "b", "resolved_ts": 1, "change_pct": 5.0}]
    out = {r["reason"]: r for r in shadow.summarize(rows)}
    assert out["a"]["n"] == 3 and out["a"]["up_pct"] == 33 and out["a"]["down_pct"] == 67
    assert out["b"]["up_pct"] == 0 and out["b"]["median"] == 5.0
