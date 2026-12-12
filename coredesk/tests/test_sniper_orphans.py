"""2026-12-11 01:33: a snipe landed while getSignatureStatuses answered 429; it was booked as
"not confirmed" and the tokens had no stop. Now the tokens are looked for, and at start an
unconfirmed buy whose tokens are in the wallet becomes an open sniper position again."""
import asyncio

from solders.pubkey import Pubkey

from desk import db, fastclimb

MINT = "EFAnwZmssevpM7Hmqm5XHBp1Q6UGhCBArJP5xFGdpump"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


class FakeExec:
    def __init__(self, bal):
        self.bal = bal

    async def rpc(self, method, params):
        assert method == "getAccountInfo"
        return {"value": {"owner": TOKEN_2022}}

    async def token_balance(self, mint, program):
        return self.bal


def _engine(bal):
    eng = fastclimb.FastClimbSniperEngine.__new__(fastclimb.FastClimbSniperEngine)
    eng.exec = FakeExec(bal)
    return eng


def test_unconfirmed_buy_with_tokens_is_adopted():
    db.log_order(MINT, "buy", "live", 0.0572, None, 0, "SIG", "failed", {"fastclimb": "not confirmed"})
    assert asyncio.run(_engine(1_576_082_657_532)._adopt_orphans()) == 1
    pos = db.open_positions()
    assert len(pos) == 1 and pos[0]["mint"] == MINT and pos[0]["mode"] == "pump"
    assert abs(pos[0]["entry_price_usd"] - 0.0572e9 / 1_576_082_657_532) < 1e-12
    assert asyncio.run(_engine(1)._adopt_orphans()) == 0          # never twice


def test_unconfirmed_buy_without_tokens_stays_failed():
    db.log_order(MINT, "buy", "live", 0.0572, None, 0, "SIG", "failed", {"fastclimb": "not confirmed"})
    assert asyncio.run(_engine(0)._adopt_orphans()) == 0
    assert db.open_positions() == []


def test_landed_anyway_finds_tokens(monkeypatch):
    monkeypatch.setattr(fastclimb, "ORPHAN_WAIT_S", 0)
    eng = _engine(5)
    mint = Pubkey.from_string(MINT)
    assert asyncio.run(eng._landed_anyway(mint, Pubkey.from_string(TOKEN_2022))) is True
    eng.exec.bal = None
    assert asyncio.run(eng._landed_anyway(mint, Pubkey.from_string(TOKEN_2022))) is False
