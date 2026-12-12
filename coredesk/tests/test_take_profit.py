import asyncio
import time

from desk import db, risk

MINT = "TakeP111111111111111111111111111111111pump"


def _open():
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM positions")
        conn.execute("DELETE FROM exits WHERE mint=?", (MINT,))
        conn.execute("INSERT INTO positions (mint, symbol, entry_ts, entry_price_usd, size_sol, peak_price_usd, "
                     "last_price_usd, status, mode, entry_costs_sol) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (MINT, "TP", time.time() - 600, 1.0, 0.1, 1.0, 1.0, "open", "paper", 0.004))


def _cycle(monkeypatch, price, fractions):
    async def prices(mints):
        return None, {MINT: price}

    async def sell(mint, size, p, reason, fraction=1.0):
        fractions.append((reason, fraction))
        return {"status": "simulated"}
    monkeypatch.setattr(risk, "_fetch_prices", prices)
    monkeypatch.setattr(risk.executor, "sell", sell)
    return asyncio.run(risk.check_all())


def test_half_is_sold_at_plus_30_and_the_rest_runs_to_the_big_trail(monkeypatch):
    _open()
    sold = []
    acts = _cycle(monkeypatch, 1.31, sold)
    assert [a["reason"] for a in acts] == ["take_profit"] and sold == [("take_profit", 0.5)]
    pos = db.open_positions()[0]
    assert pos["size_sol"] == 0.05 and pos["tp1_done"] == 1 and abs(pos["entry_costs_sol"] - 0.002) < 1e-9
    assert _cycle(monkeypatch, 1.80, sold) == []           # no second take-profit, no trail below +100%
    assert _cycle(monkeypatch, 1.20, sold) == []           # +80% peak back to +20%: the rest still runs
    assert _cycle(monkeypatch, 3.00, sold) == []           # +200%: trail armed
    acts = _cycle(monkeypatch, 2.35, sold)                  # 20% under the +200% peak
    assert [a["reason"] for a in acts] == ["trailing_stop"] and sold[-1] == ("trailing_stop", 1.0)
    with db.connect() as conn:
        rows = conn.execute("SELECT reason, size_sol FROM exits WHERE mint=? ORDER BY ts", (MINT,)).fetchall()
    assert [(r[0], round(r[1], 3)) for r in rows] == [("take_profit", 0.05), ("trailing_stop", 0.05)]


def test_after_the_half_the_rest_is_sold_at_the_entry_not_at_minus_6(monkeypatch):
    _open()
    sold = []
    _cycle(monkeypatch, 1.35, sold)
    assert _cycle(monkeypatch, 1.01, sold) == []           # still above the entry
    acts = _cycle(monkeypatch, 0.99, sold)
    assert [a["reason"] for a in acts] == ["break_even"] and sold[-1] == ("break_even", 1.0)
    assert db.open_positions() == []


def test_below_plus_30_nothing_is_taken(monkeypatch):
    _open()
    sold = []
    assert _cycle(monkeypatch, 1.29, sold) == [] and sold == []
    assert _cycle(monkeypatch, 1.05, sold) == []           # before the half, a dip is no break-even exit
