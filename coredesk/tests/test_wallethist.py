import asyncio

from desk import solprice, wallethist

OWNER = "FVUyou5S4BBPRRK1f4TUUGgE2BKg3YHncFUXGDGgHnau"
MEME = "9FqpY62e1HqSqDvXXnx4DhTqErS27ngrvXsJVzhtpump"


def _tx(sol_delta, tok_pre=None, tok_post=None, err=None, owner_index=0):
    keys = [{"pubkey": "Other111111111111111111111111111111111111111"}] * owner_index + [{"pubkey": OWNER}]
    bal = lambda n: [{"owner": OWNER, "mint": MEME, "uiTokenAmount": {"amount": str(n)}}] if n is not None else []
    return {"transaction": {"message": {"accountKeys": keys}},
            "meta": {"err": err, "preBalances": [0] * owner_index + [1_000_000_000],
                     "postBalances": [0] * owner_index + [1_000_000_000 + int(sol_delta * 1e9)],
                     "preTokenBalances": bal(tok_pre), "postTokenBalances": bal(tok_post)}}


def test_buy_sell_refund_and_failed_are_told_apart():
    assert wallethist.classify(_tx(-0.10152, None, 21990), OWNER) == {"sol": -0.10152, "kind": "buy", "mint": MEME}
    assert wallethist.classify(_tx(0.08048, 21990, 0), OWNER)["kind"] == "sell"
    assert wallethist.classify(_tx(0.00151), OWNER) == {"sol": 0.00151, "kind": "refund", "mint": None}
    assert wallethist.classify(_tx(-0.000005, err={"x": 1}), OWNER)["kind"] == "failed"
    assert wallethist.classify(_tx(0.3), OWNER)["kind"] == "in"
    assert wallethist.classify(_tx(-0.1, None, 5, owner_index=3), OWNER)["kind"] == "buy"   # wallet not the first key
    assert wallethist.classify(None, OWNER) is None
    assert wallethist.classify(_tx(0.1), "Someone1111111111111111111111111111111111111") is None


def test_refresh_reads_new_signatures_once_and_retries_a_failed_read(monkeypatch):
    wallethist._state.update(txs=[], seen=set(), error=None, ts=None)
    calls = []

    async def sigs(owner, limit):
        return [{"signature": "B", "blockTime": 200}, {"signature": "A", "blockTime": 100}]

    async def get(sig):
        calls.append(sig)
        if sig == "A" and calls.count("A") == 1:
            raise RuntimeError("429")
        return _tx(-0.1, None, 5)
    monkeypatch.setattr(wallethist.wallet, "public_key", lambda: OWNER)
    monkeypatch.setattr(wallethist.rpc, "recent_signatures", sigs)
    monkeypatch.setattr(wallethist.rpc, "get_parsed_transaction", get)
    asyncio.run(wallethist.refresh())
    assert [t["sig"] for t in wallethist._state["txs"]] == ["B"] and wallethist._state["error"] == "RuntimeError"
    asyncio.run(wallethist.refresh())
    assert [t["sig"] for t in wallethist._state["txs"]] == ["B", "A"] and wallethist._state["error"] is None
    asyncio.run(wallethist.refresh())
    assert calls == ["B", "A", "A"]                       # nothing read twice once it worked


def test_sol_in_euros_uses_the_eurc_rate(monkeypatch):
    pairs = [{"baseToken": {"address": solprice.WSOL}, "quoteToken": {"symbol": "USDC"}, "priceUsd": "60", "liquidity": {"usd": 9e6}},
             {"baseToken": {"address": solprice.EURC}, "quoteToken": {"symbol": "USDC"}, "priceUsd": "1.2", "liquidity": {"usd": 1e6}}]

    async def get(mints):
        return pairs
    monkeypatch.setattr(solprice.dexscreener, "get_pairs_for_mints", get)
    solprice._state.update(usd=None, ts=None, eur_usd=None)
    asyncio.run(solprice.refresh())
    assert solprice.usd() == 60 and abs(solprice.eur() - 50) < 1e-9
