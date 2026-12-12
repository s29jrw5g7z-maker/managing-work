"""The live path with fakes only: no money, no network, a fresh throwaway
keypair. Signing fills only this wallet's slot; a buy needs the position
size plus the SOL reserve in the wallet."""
import asyncio
import base64
import dataclasses

import pytest
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0, to_bytes_versioned
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from desk import db, executor, jupiter, rpc, wallet
from desk.guard import LAMPORTS_PER_SOL

ME = Keypair()


def unsigned(signers):
    ix = Instruction(Pubkey.default(), b"", [AccountMeta(s, True, True) for s in signers])
    msg = MessageV0.try_compile(signers[0], [ix], [], Hash.default())
    return bytes(VersionedTransaction.populate(msg, [Signature.default()] * len(signers)))


@pytest.fixture
def live(monkeypatch):
    cfg = dataclasses.replace(executor.CONFIG, live_trading=True, jupiter_api_key="j",
                              solana_private_key=str(ME))
    for mod in (executor, wallet):
        monkeypatch.setattr(mod, "CONFIG", cfg)
    return cfg


def test_sign_single_signer(live):
    tx = VersionedTransaction.from_bytes(wallet.sign_versioned_tx(unsigned([ME.pubkey()])))
    assert tx.signatures[0] == ME.sign_message(to_bytes_versioned(tx.message))
    assert tx.verify_with_results() == [True]


def test_sign_keeps_other_signer_slot(live):
    payer = Keypair()   # e.g. Jupiter paying the fee in a gasless swap
    raw = VersionedTransaction.from_bytes(unsigned([payer.pubkey(), ME.pubkey()]))
    pre = VersionedTransaction.populate(raw.message, [payer.sign_message(to_bytes_versioned(raw.message)),
                                                      Signature.default()])
    tx = VersionedTransaction.from_bytes(wallet.sign_versioned_tx(bytes(pre)))
    assert tx.verify_with_results() == [True, True]


def test_refuses_tx_without_my_slot(live):
    with pytest.raises(RuntimeError):
        wallet.sign_versioned_tx(unsigned([Keypair().pubkey()]))


def _fake_jupiter(monkeypatch, calls):
    async def order(i, o, amount, taker, slip):
        calls.append(("order", i, o, amount, taker))
        return {"transaction": base64.b64encode(unsigned([Pubkey.from_string(taker)])).decode(),
                "requestId": "r1", "priceImpactPct": "0.001"}

    async def execute(signed, rid):
        tx = VersionedTransaction.from_bytes(base64.b64decode(signed))
        assert tx.verify_with_results() == [True]
        calls.append(("execute", rid))
        return {"status": "Success", "signature": "SIG"}
    monkeypatch.setattr(jupiter, "get_order", order)
    monkeypatch.setattr(jupiter, "execute_signed", execute)


def test_buy_needs_size_plus_reserve(live, monkeypatch, good):
    calls = []
    _fake_jupiter(monkeypatch, calls)

    async def bal(owner):
        return int(0.09 * LAMPORTS_PER_SOL)   # 0.08 position + 0.02 reserve = 0.10 needed
    monkeypatch.setattr(rpc, "get_sol_balance", bal)
    with pytest.raises(executor.ExecutionRejected, match="te weinig SOL"):
        asyncio.run(executor.buy(good))
    assert calls == [] and not db.has_open_position(good.mint)


def test_live_buy_and_sell_sign_and_send(live, monkeypatch, good):
    calls = []
    _fake_jupiter(monkeypatch, calls)

    async def bal(owner):
        return int(0.5 * LAMPORTS_PER_SOL)

    async def tokens(owner, mint):
        return 12345
    monkeypatch.setattr(rpc, "get_sol_balance", bal)
    monkeypatch.setattr(rpc, "get_token_balance_raw", tokens)
    res = asyncio.run(executor.buy(good))
    assert res["status"] == "filled" and db.has_open_position(good.mint)
    assert calls[0] == ("order", jupiter.SOL_MINT, good.mint, int(0.08 * LAMPORTS_PER_SOL), str(ME.pubkey()))
    out = asyncio.run(executor.sell(good.mint, 0.08, 0.01, "stop"))
    assert out["status"] == "Success"
    assert calls[2] == ("order", good.mint, jupiter.SOL_MINT, 12345, str(ME.pubkey()))
    assert [c[0] for c in calls] == ["order", "execute", "order", "execute"]


def test_jupiter_error_is_clear_and_sends_nothing(live, monkeypatch, good):
    async def bal(owner):
        return int(0.5 * LAMPORTS_PER_SOL)

    async def order(*a):
        return {"transaction": "", "errorMessage": "Insufficient funds", "requestId": "r"}

    async def execute(*a):
        raise AssertionError("must not send")

    async def tokens(owner, mint):
        return 5
    monkeypatch.setattr(rpc, "get_sol_balance", bal)
    monkeypatch.setattr(rpc, "get_token_balance_raw", tokens)
    monkeypatch.setattr(jupiter, "get_order", order)
    monkeypatch.setattr(jupiter, "execute_signed", execute)
    with pytest.raises(executor.ExecutionRejected, match="Jupiter: Insufficient funds"):
        asyncio.run(executor.buy(good))
    assert asyncio.run(executor.sell(good.mint, 0.08, 0.01, "stop"))["status"] == "Jupiter: Insufficient funds"
