"""The four entry rules from the 2026-12-09 analysis of 11 live core trades."""
import asyncio
import dataclasses
import time

from desk import db, guard, loop


def run(c):
    return asyncio.run(guard.run(c))


def candles(low: float, last: float, n: int = 60):
    return [[1000 + 60 * i, low * 1.1, last * 1.01, low, low * 1.1 if i < n - 1 else last, 1.0] for i in range(n)]


def test_close_to_hour_low_passes(fakes, good):
    ev, steps, why = run(good)
    assert why is None and 10 < ev["above_1h_low_pct"] < 12
    assert any(s.startswith("Instap:") for s in steps)


def test_bought_after_the_run_up_is_rejected(fakes, good):
    fakes["candles"] = candles(0.006, 0.01)  # +67% above the low, like RUMORS#2 / ForeFork
    _, _, why = run(good)
    assert why.startswith("late_entry:")


def test_big_one_hour_rise_rejected_before_any_lookup(fakes, good):
    _, _, why = run(dataclasses.replace(good, price_change_h1_pct=485.0))  # 4a3A
    assert why.startswith("late_entry:") and "1 hour" in why


def test_no_candles_fails_closed(fakes, good):
    fakes["candles"] = RuntimeError("429")
    _, _, why = run(good)
    assert why.startswith("late_entry_unknown:")
    fakes["candles"] = candles(0.009, 0.01, n=5)
    _, _, why = run(dataclasses.replace(good, mint="MINT2"))
    assert why.startswith("late_entry_unknown:")


def test_missing_one_hour_change_fails_closed(fakes, good):
    _, _, why = run(dataclasses.replace(good, price_change_h1_pct=None))
    assert why.startswith("price_change_unknown:")


def test_round_trip_measured_twice_worse_counts(fakes, good, monkeypatch):
    from desk import jupiter
    backs = iter([78_000_000, 75_000_000])  # 2.5% then 6.25% on 0.08 SOL

    async def quote(i, o, amount):
        if i == jupiter.SOL_MINT:
            return {"outAmount": "5000000", "routePlan": [{}]}
        return {"outAmount": str(next(backs)), "routePlan": [{}]}

    monkeypatch.setattr(jupiter, "get_quote", quote)
    _, _, why = run(good)
    assert why.startswith("round_trip_loss:")


def test_no_rebuy_above_last_entry(fakes, good):
    db.open_position(good.mint, good.symbol, 0.008, 0.1)
    db.close_position(good.mint)
    _, _, why = run(good)  # 0.01 > 0.008
    assert why.startswith("rebuy_higher:")
    _, _, why = run(dataclasses.replace(good, price_usd=0.0075))
    assert why is None


def test_six_hours_after_any_exit():
    db.log_exit("W", "W", "trailing_stop", 1.0, 12.0)
    now = time.time()
    assert loop.recently_exited("W", now + 5.9 * 3600)
    assert not loop.recently_exited("W", now + 6.1 * 3600)


def test_rank_falls_back_to_volume_rank(good):
    from desk import agents, scout
    now = time.time()
    for i in range(30):
        scout.VOLUME_SEEN[f"M{i}"] = (now, 1000.0 * i)
    scout.VOLUME_SEEN[good.mint] = (now, 50_000.0)
    v = agents.rank(good)
    assert v["vote"] == "yes" and "volume #1 van 31" in v["note"]
    scout.VOLUME_SEEN[good.mint] = (now, 500.0)
    assert agents.rank(good)["vote"] == "abstain"
    scout.VOLUME_SEEN.clear()
    assert agents.rank(good)["note"] == "niet in trending"


def test_wallet_goal_message_once(monkeypatch, tmp_path):
    import dataclasses as dc
    from desk import alerts, solprice, walletbal
    sent = []
    monkeypatch.setattr(alerts, "notify", lambda text, **kw: sent.append(text))
    monkeypatch.setattr(solprice, "usd", lambda now=None: 140.0)
    monkeypatch.setattr(walletbal, "CONFIG", dc.replace(walletbal.CONFIG, wallet_goal_usd=500.0,
                                                         wallet_goal_flag_path=str(tmp_path / "GOAL_SENT")))
    walletbal._state["sol"] = 0.53        # $74: not yet
    assert not walletbal.check_goal() and not sent
    walletbal._state["sol"] = 3.6         # $504
    assert walletbal.check_goal() and "Doel bereikt" in sent[0]
    assert not walletbal.check_goal() and len(sent) == 1   # never twice
    walletbal._state["sol"] = None


def test_wallet_value_counts_tokens_like_phantom(monkeypatch):
    from desk import rpc, solprice, walletbal
    from desk.sources import dexscreener

    async def accounts(owner):
        return [{"mint": "LIVE", "ui": 1000.0}, {"mint": "DEAD", "ui": 8497.7}, {"mint": "ZERO", "ui": 0.0}]

    async def pairs(mints, max_age=2.0):
        return [{"baseToken": {"address": "LIVE"}, "priceUsd": "0.014", "liquidity": {"usd": 90000}}]

    monkeypatch.setattr(rpc, "get_token_accounts", accounts)
    monkeypatch.setattr(dexscreener, "get_pairs_for_mints", pairs)
    monkeypatch.setattr(solprice, "usd", lambda now=None: 140.0)
    from desk import db
    db.open_position("LIVE", "LIVE", 0.014, 0.1, mode="live")     # an open position counts up to 20x its cost
    value, n = asyncio.run(walletbal.tokens_value_sol("ADDR"))
    assert n == 2 and abs(value - 0.1) < 1e-9   # 1000 x $0.014 = $14 = 0.1 SOL; the rugged one counts 0


def test_core_diagram_shows_last_voted_coin_not_a_filter_reject():
    from desk import dashboard
    db.log_event("card", "pass_no_buy", "M1", "LILBOO", {"steps": [], "votes": [{"agent": "FEED", "vote": "yes"}]})
    db.log_event("card", "reject", "M2", "ETCHY", {"steps": ["Gevonden"], "votes": []})
    st = dashboard.build_state()
    assert st["latest"]["symbol"] == "ETCHY"
    assert st["latest_voted"]["symbol"] == "LILBOO" and st["latest_voted"]["votes"][0]["agent"] == "FEED"


def test_sniper_stake_is_fixed_at_010():
    from desk import fastclimb
    from desk.guard import position_size_lamports
    assert fastclimb.sniper_size_lamports() == min(position_size_lamports(), 100_000_000)
