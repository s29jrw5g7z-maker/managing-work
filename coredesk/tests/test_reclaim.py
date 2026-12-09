import asyncio
import base64
import time
from types import SimpleNamespace

from solders.keypair import Keypair
from solders.transaction import VersionedTransaction

from desk import db, executor, reclaim, rpc, wallet

SPL, T22 = rpc.TOKEN_PROGRAMS


def test_only_empty_unused_accounts_are_closed():
    accs = [{"address": "A", "mint": "Old", "amount": 0, "program": SPL},
            {"address": "B", "mint": "Held", "amount": 5, "program": SPL},
            {"address": "C", "mint": "Open", "amount": 0, "program": SPL},
            {"address": "D", "mint": "JustBought", "amount": 0, "program": T22}]
    assert [a["address"] for a in reclaim.closable(accs, {"Open"}, {"JustBought"})] == ["A"]


def test_close_transaction_is_signed_and_only_closes(monkeypatch):
    kp = Keypair()
    monkeypatch.setattr(wallet, "_load_keypair", lambda: kp)
    acc1, acc2 = str(Keypair().pubkey()), str(Keypair().pubkey())
    raw = wallet.sign_close_accounts([(acc1, SPL), (acc2, T22)], "11111111111111111111111111111111")
    tx = VersionedTransaction.from_bytes(raw)
    keys = tx.message.account_keys
    assert keys[0] == kp.pubkey() and tx.message.header.num_required_signatures == 1
    assert tx.verify_with_results() == [True]
    ixs = tx.message.instructions
    assert [str(keys[i.program_id_index]) for i in ixs] == [SPL, T22]
    assert all(bytes(i.data) == bytes([9]) for i in ixs)  # CloseAccount, nothing else


def test_reclaim_skips_open_positions_and_fresh_buys(monkeypatch):
    db.init_db()
    db.open_position("Open", "O", 1.0, 0.1, mode="live")
    db.log_order("Fresh", "buy", "live", 0.1, 1.0, 300, "s", "Success")
    monkeypatch.setattr(reclaim, "CONFIG", SimpleNamespace(live_trading=True, require_live_prerequisites=lambda: []))
    accs = [{"address": a, "mint": m, "amount": 0, "program": SPL}
            for a, m in (("A1", "Old1"), ("A2", "Open"), ("A3", "Fresh"), ("A4", "Old2"))]
    closed, sent = [], []

    async def accounts(owner):
        return accs

    async def blockhash():
        return "h"

    async def send(b64):
        sent.append(base64.b64decode(b64))
        return "sig"

    monkeypatch.setattr(wallet, "public_key", lambda: "Me")
    monkeypatch.setattr(wallet, "sign_close_accounts", lambda pairs, h: closed.extend(pairs) or b"tx")
    monkeypatch.setattr(rpc, "get_token_accounts", accounts)
    monkeypatch.setattr(rpc, "get_latest_blockhash", blockhash)
    monkeypatch.setattr(rpc, "send_transaction", send)
    assert asyncio.run(reclaim.reclaim_once(time.time())) == 2
    assert [a for a, _ in closed] == ["A1", "A4"] and sent == [b"tx"]
    assert not executor.TX_LOCK.locked()


def test_reclaim_does_nothing_in_paper_mode():
    assert asyncio.run(reclaim.reclaim_once()) == 0
