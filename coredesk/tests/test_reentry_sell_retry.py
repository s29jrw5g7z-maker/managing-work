import asyncio
import time
from types import SimpleNamespace

from desk import db, executor, jupiter, loop, rpc, wallet


def test_no_rebuy_right_after_an_exit():
    db.init_db()
    db.log_exit("LossMint", "L", "stop_loss", 1.0, -9.3)
    db.log_exit("WinMint", "W", "trailing_stop", 1.0, 19.9)
    now = time.time()
    assert loop.recently_exited("LossMint", now) and loop.recently_exited("WinMint", now)
    assert loop.skip("LossMint") and not loop.recently_exited("NeverMint", now)
    # 2026-12-09: both wait 6 hours (RUMORS and UEI were bought back 1-2 hours after a win and lost)
    later = now + 5 * 3600
    assert loop.recently_exited("WinMint", later) and loop.recently_exited("LossMint", later)
    assert not loop.recently_exited("WinMint", now + 6.1 * 3600)
    assert not loop.recently_exited("LossMint", now + 6.1 * 3600)


def test_failed_exit_retries_at_once_with_wider_slippage(monkeypatch):
    db.init_db()
    monkeypatch.setattr(executor, "CONFIG", SimpleNamespace(
        live_trading=True, slippage_bps=300, require_live_prerequisites=lambda: []))
    asked, results = [], iter([{"status": "Failed"}, {"status": "Success", "signature": "sig2"}])

    async def balance(owner, mint):
        return 1000

    async def order(inp, out, amount, taker, slippage):
        asked.append(slippage)
        return {"transaction": "tx", "requestId": "r"}

    async def execute(signed, request_id):
        return next(results)

    monkeypatch.setattr(rpc, "get_token_balance_raw", balance)
    monkeypatch.setattr(wallet, "public_key", lambda: "Me")
    monkeypatch.setattr(wallet, "sign_versioned_tx", lambda tx: tx)
    monkeypatch.setattr(jupiter, "get_order", order)
    monkeypatch.setattr(jupiter, "decode_unsigned_tx", lambda o: o)
    monkeypatch.setattr(jupiter, "encode_signed_tx", lambda t: "signed")
    monkeypatch.setattr(jupiter, "execute_signed", execute)
    monkeypatch.setattr(executor, "_sol_received", lambda r, t: asyncio.sleep(0, 0.095))
    res = asyncio.run(executor.sell("M", 0.1, 1.0, "stop_loss"))
    assert res["status"] == "Success" and res["tx_sig"] == "sig2"
    assert asked == [300, executor.EXIT_RETRY_SLIPPAGE_BPS]


def test_live_exit_records_what_the_wallet_really_got(monkeypatch):
    from desk import risk
    db.init_db()
    db.open_position("DugeMint", "DUGE", 1.0, 0.1, mode="live")
    pos = [p for p in db.open_positions() if p["mint"] == "DugeMint"][0]

    async def sold(mint, size, price, reason):
        return {"status": "Success", "price_usd": price, "sol_out": 0.0896}
    monkeypatch.setattr(risk.executor, "sell", sold)
    action = asyncio.run(risk._sell_and_close(pos, "trailing_stop", 1.138, 13.8))
    assert round(action["pnl_pct"], 1) == -10.4  # not the +13.8% DexScreener showed
    with db.connect() as conn:
        assert round(conn.execute("SELECT pnl_pct FROM exits WHERE mint='DugeMint'").fetchone()[0], 1) == -10.4


def test_sol_received_prefers_jupiter_then_the_chain(monkeypatch):
    assert asyncio.run(executor._sol_received({"outputAmountResult": "89600000"}, "Me")) == 0.0896

    async def change(sig, owner):
        return 107_000_000
    monkeypatch.setattr(rpc, "sol_change", change)
    assert asyncio.run(executor._sol_received({"signature": "s"}, "Me")) == 0.107

    async def boom(sig, owner):
        raise RuntimeError("rpc down")
    monkeypatch.setattr(rpc, "sol_change", boom)
    assert asyncio.run(executor._sol_received({"signature": "s"}, "Me")) is None


def test_two_losses_in_a_day_block_the_coin_for_24_hours():
    db.init_db()
    db.log_exit("Bitcat", "BITCAT", "stop_loss", 1.0, -9.3)
    db.log_exit("Bitcat", "BITCAT", "stop_loss", 1.0, -8.7)
    now = time.time()
    assert loop.recently_exited("Bitcat", now + 5 * 3600)     # past the 4-hour loss pause, still blocked
    assert not loop.recently_exited("Bitcat", now + 25 * 3600)
    assert loop.cooldown_for("reject", "chasing_pump") == loop.SOFT_RETRY_SECONDS


def test_empty_wallet_sell_says_no_balance(monkeypatch):
    db.init_db()
    monkeypatch.setattr(executor, "CONFIG", SimpleNamespace(
        live_trading=True, slippage_bps=300, require_live_prerequisites=lambda: []))

    async def balance(owner, mint):
        return 0
    monkeypatch.setattr(rpc, "get_token_balance_raw", balance)
    monkeypatch.setattr(wallet, "public_key", lambda: "Me")
    assert asyncio.run(executor.sell("M", 0.1, 1.0, "stop_loss"))["status"] == executor.NO_BALANCE


def test_position_without_tokens_is_closed_after_three_empty_sells(monkeypatch):
    # 2026-12-09: XDC NET's tokens had left the wallet, the bot kept it open and
    # tried to sell it every 3 s ("failed (rejected)") for over an hour.
    from desk import risk
    db.init_db()
    db.open_position("GoneMint", "GONE", 1.0, 0.14, mode="live")
    with db.connect() as conn:
        conn.execute("UPDATE positions SET entry_ts=? WHERE mint='GoneMint'", (time.time() - 3600,))
    risk._empty_reads.clear()

    async def empty(mint, size, price, reason):
        return {"status": executor.NO_BALANCE, "price_usd": price}
    monkeypatch.setattr(risk.executor, "sell", empty)
    for _ in range(risk.EMPTY_READS_TO_CLOSE - 1):
        pos = [p for p in db.open_positions() if p["mint"] == "GoneMint"][0]
        assert asyncio.run(risk._sell_and_close(pos, "stop_loss", 0.9, -10.0)) is None
        assert any(p["mint"] == "GoneMint" for p in db.open_positions())
    pos = [p for p in db.open_positions() if p["mint"] == "GoneMint"][0]
    assert asyncio.run(risk._sell_and_close(pos, "stop_loss", 0.9, -10.0)) is None
    assert not any(p["mint"] == "GoneMint" for p in db.open_positions())
    with db.connect() as conn:  # unknown result: no exit row, so the totals are not guessed
        assert conn.execute("SELECT COUNT(*) FROM exits WHERE mint='GoneMint'").fetchone()[0] == 0


def test_fresh_buy_reading_empty_is_not_closed(monkeypatch):
    from desk import risk
    db.init_db()
    db.open_position("FreshMint", "FRESH", 1.0, 0.14, mode="live")
    risk._empty_reads.clear()

    async def empty(mint, size, price, reason):
        return {"status": executor.NO_BALANCE, "price_usd": price}
    monkeypatch.setattr(risk.executor, "sell", empty)
    for _ in range(risk.EMPTY_READS_TO_CLOSE + 2):
        pos = [p for p in db.open_positions() if p["mint"] == "FreshMint"][0]
        asyncio.run(risk._sell_and_close(pos, "stop_loss", 0.9, -10.0))
    assert any(p["mint"] == "FreshMint" for p in db.open_positions())  # RPC may still lag after a buy
