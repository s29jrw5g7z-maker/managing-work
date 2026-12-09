import asyncio
import time

from desk import db, risk
import dataclasses

from desk.config import CONFIG

MINT = "Quote111111111111111111111111111111111pump"


def _open(entry=1.0):
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM positions")
        conn.execute("INSERT INTO positions (mint, symbol, entry_ts, entry_price_usd, size_sol, peak_price_usd, "
                     "last_price_usd, status, mode) VALUES (?,?,?,?,?,?,?,?,?)",
                     (MINT, "Q", time.time() - 60, entry, 0.1, entry, entry, "open", "live"))


def _run(monkeypatch, screen, out_lamports, live=True):
    _open()
    risk._amounts.clear()
    monkeypatch.setattr(risk, "CONFIG", dataclasses.replace(CONFIG, live_trading=live))

    async def prices(mints):
        return None, {MINT: screen}

    async def quote(i, o, amount):
        return {"outAmount": str(out_lamports)}

    async def bal(owner, mint):
        return 5000

    async def sell(mint, size, price, reason):
        return {"status": "simulated"}
    monkeypatch.setattr(risk, "_fetch_prices", prices)
    monkeypatch.setattr(risk.jupiter, "get_quote", quote)
    monkeypatch.setattr("desk.rpc.get_token_balance_raw", bal)
    monkeypatch.setattr("desk.wallet.public_key", lambda: "Me")
    monkeypatch.setattr(risk.executor, "sell", sell)
    return asyncio.run(risk.check_all())


def test_a_real_sell_quote_below_the_stop_sells_while_the_screen_lags(monkeypatch):
    acts = _run(monkeypatch, screen=0.99, out_lamports=90_000_000)   # screen -1%, a sell gives -10%
    assert [a["reason"] for a in acts] == ["stop_loss"]


def test_a_fine_quote_holds(monkeypatch):
    assert _run(monkeypatch, screen=0.99, out_lamports=98_000_000) == []


def test_no_quote_in_paper_mode(monkeypatch):
    assert _run(monkeypatch, screen=0.99, out_lamports=1, live=False) == []
