import asyncio

from desk import rpc

OWNER = "6Vo324JDPx5nYJq4x6sGjoM7BEi2C8vZ8gn4rDpjJ8Sq"
MINT = "FecKHJGmYN5MsvmSxoue8ri4VeJWMCfyiz8jrtgSpump"


def test_associated_addresses_differ_per_program():
    a, b = rpc.associated_token_addresses(OWNER, MINT)
    assert a != b and len(a) >= 32


def test_refused_index_read_falls_back_to_atas(monkeypatch):
    asked = []

    async def fake_rpc(client, method, params):
        asked.append(method)
        if method == "getTokenAccountsByOwner":
            raise rpc.RPCError("RPC getTokenAccountsByOwner error: {'code': -32010}")
        assert params[0] == rpc.associated_token_addresses(OWNER, MINT)
        acc = {"data": {"parsed": {"info": {"mint": MINT, "tokenAmount": {"amount": "1234"}}}}}
        return {"value": [None, acc]}

    monkeypatch.setattr(rpc, "_rpc", fake_rpc)
    assert asyncio.run(rpc.get_token_balance_raw(OWNER, MINT)) == 1234
    assert asked == ["getTokenAccountsByOwner", "getMultipleAccounts"]


def test_fallback_failure_still_raises(monkeypatch):
    async def fake_rpc(client, method, params):
        raise rpc.RPCError(f"RPC {method}: HTTP 429")

    monkeypatch.setattr(rpc, "_rpc", fake_rpc)
    try:
        asyncio.run(rpc.get_token_balance_raw(OWNER, MINT))
    except rpc.RPCError:
        return
    raise AssertionError("expected RPCError")
