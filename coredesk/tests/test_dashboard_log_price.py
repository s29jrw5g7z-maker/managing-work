import json

from desk import dashboard, solprice


def test_sol_price_from_the_deepest_stable_pair():
    w = solprice.WSOL
    pairs = [
        {"baseToken": {"address": w}, "quoteToken": {"symbol": "USDC"}, "priceUsd": "140.1", "liquidity": {"usd": 5e6}},
        {"baseToken": {"address": w}, "quoteToken": {"symbol": "USDT"}, "priceUsd": "139.0", "liquidity": {"usd": 1e6}},
        {"baseToken": {"address": w}, "quoteToken": {"symbol": "BONK"}, "priceUsd": "1.0", "liquidity": {"usd": 9e9}},
        {"baseToken": {"address": "x"}, "quoteToken": {"symbol": "USDC"}, "priceUsd": "2.0", "liquidity": {"usd": 9e9}},
    ]
    assert solprice.pick_price(pairs) == 140.1
    assert solprice.pick_price([]) is None


def test_stale_price_is_not_shown():
    solprice._state.update(usd=140.0, ts=1000.0)
    assert solprice.usd(now=1100.0) == 140.0
    assert solprice.usd(now=1000.0 + solprice.STALE_AFTER_SECONDS + 1) is None


def _card(result, steps, votes=()):
    return {"ts": 1.0, "kind": "card", "symbol": "ABC", "text": result,
            "data_json": json.dumps({"steps": steps, "votes": list(votes)})}


def test_log_rows_say_who_acted_and_why():
    r = dashboard.log_row(_card("reject", ["Gevonden", "Afgewezen: lp_not_locked: LP 0% locked"]))
    assert (r["who"], r["tone"], r["title"]) == ("GUARD", "bad", "$ABC · afgewezen") and r["sub"]
    r = dashboard.log_row(_card("pass_no_buy", ["Geen koop: nee van WHALE, 3/8 eens"],
                                [{"vote": "yes"}] * 3 + [{"vote": "no"}] + [{"vote": "abstain"}] * 4))
    assert r["who"] == "CORE" and r["title"] == "$ABC · 3/8 agents ja" and "WHALE" in r["sub"]
    r = dashboard.log_row({"ts": 1.0, "kind": "buy", "symbol": "ABC", "text": "Gekocht $ABC", "data_json": None})
    assert (r["who"], r["tone"]) == ("EXECUTE", "good")


def test_today_counts_only_trades_since_amsterdam_midnight():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from desk import dashboard
    tz = ZoneInfo("Europe/Amsterdam")
    now = datetime(2026, 12, 9, 10, 0, tzinfo=tz).timestamp()
    exits = [
        {"ts": datetime(2026, 12, 8, 23, 50, tzinfo=tz).timestamp(), "symbol": "OLD", "pnl_pct": 50.0,
         "net_pnl_sol": None, "gross_pnl_sol": 0.05},
        {"ts": datetime(2026, 12, 9, 0, 30, tzinfo=tz).timestamp(), "symbol": "UEI", "pnl_pct": 14.5,
         "net_pnl_sol": None, "gross_pnl_sol": 0.0145},
        {"ts": datetime(2026, 12, 9, 5, 0, tzinfo=tz).timestamp(), "symbol": "BITCAT", "pnl_pct": -9.0,
         "net_pnl_sol": None, "gross_pnl_sol": -0.009},
    ]
    t = dashboard.today_summary(exits, now)
    assert t["trades"] == 2 and t["wins"] == 1 and t["losses"] == 1
    assert abs(t["pnl_sol"] - 0.0055) < 1e-9 and t["best"] == {"symbol": "UEI", "pnl_pct": 14.5}
