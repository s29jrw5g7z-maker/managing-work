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
    # after 1.5 hours the winner may come back, the loser not yet
    later = now + 1.5 * 3600
    assert not loop.recently_exited("WinMint", later) and loop.recently_exited("LossMint", later)
    assert not loop.recently_exited("LossMint", now + 5 * 3600)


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
    res = asyncio.run(executor.sell("M", 0.1, 1.0, "stop_loss"))
    assert res["status"] == "Success" and res["tx_sig"] == "sig2"
    assert asked == [300, executor.EXIT_RETRY_SLIPPAGE_BPS]
