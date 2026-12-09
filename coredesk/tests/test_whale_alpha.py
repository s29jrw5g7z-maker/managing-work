"""WHALE and ALPHA on Helius Parsed Events: parsing, votes, and that no key,
an error or a strange answer means abstain (never a yes) and never leaks the key."""
import asyncio
import dataclasses

import httpx
import pytest

from desk import agents, helius

MINT = "MINT1"
W = helius.WSOL
L = helius.LAMPORTS


def swap(payer, side, sol, t=1000, summary=True):
    tx = {"feePayer": payer, "blockTime": t, "transactionStatus": "OK", "tokenTransfers": []}
    if summary:
        pd = ({"type": "swap", "input_mint": W, "output_mint": MINT, "in_amount": str(int(sol * L))}
              if side == "buy" else
              {"type": "swap", "input_mint": MINT, "output_mint": W, "actual_out_amount": str(int(sol * L))})
        tx["summary"] = {"type": "swap", "parsedData": pd}
    elif side == "buy":
        tx["tokenTransfers"] = [{"mint": W, "fromUserAccount": payer, "toUserAccount": "POOL", "rawTokenAmount": int(sol * L)},
                                {"mint": MINT, "fromUserAccount": "POOL", "toUserAccount": payer, "rawTokenAmount": 5}]
    else:
        tx["tokenTransfers"] = [{"mint": MINT, "fromUserAccount": payer, "toUserAccount": "POOL", "rawTokenAmount": 5},
                                {"mint": W, "fromUserAccount": "POOL", "toUserAccount": payer, "rawTokenAmount": int(sol * L)}]
    return {"parserStatus": "OK", "parsed": tx}


def flow(rows):
    return helius.flow_from(rows, MINT)


def test_parses_summary_and_transfers():
    f = flow([swap("A", "buy", 2.0, t=100), swap("B", "sell", 1.0, t=160, summary=False),
              swap("A", "buy", 1.0, t=130, summary=False),
              {"parserStatus": "ERROR"}, {"parserStatus": "OK", "parsed": {"feePayer": "X", "transactionStatus": "ERROR"}}])
    assert f.swaps == 3 and f.span_s == 60
    assert f.buys == {"A": 3.0} and f.sells == {"B": 1.0}


def test_arbitrage_and_other_pairs_are_ignored():
    arb = {"parserStatus": "OK", "parsed": {"feePayer": "A", "transactionStatus": "OK", "tokenTransfers": [
        {"mint": MINT, "fromUserAccount": "A", "toUserAccount": "P", "rawTokenAmount": 5},
        {"mint": MINT, "fromUserAccount": "P", "toUserAccount": "A", "rawTokenAmount": 6},
        {"mint": W, "fromUserAccount": "A", "toUserAccount": "P", "rawTokenAmount": L}]}}
    usdc = {"parserStatus": "OK", "parsed": {"feePayer": "B", "transactionStatus": "OK", "summary": {
        "parsedData": {"type": "swap", "input_mint": "USDC", "output_mint": MINT, "in_amount": "5"}}}}
    assert flow([arb, usdc]).swaps == 0


def test_alpha_votes():
    many = [swap(f"w{i}", "buy", 0.5) for i in range(25)]
    assert agents.alpha(flow(many))["vote"] == "yes"
    few = [swap("A", "buy", 3.0) for _ in range(15)] + [swap(f"w{i}", "buy", 0.1) for i in range(10)]
    assert agents.alpha(flow(few))["vote"] == "no"           # top-3 holds almost all buying
    assert agents.alpha(flow(many[:10]))["vote"] == "abstain"  # too few swaps to judge
    assert agents.alpha(None, "niet gekoppeld (Helius-key nodig)")["vote"] == "abstain"


def test_whale_votes():
    base = [swap(f"w{i}", "buy", 0.2) for i in range(10)]
    assert agents.whale(flow(base + [swap("BIG1", "buy", 6), swap("BIG2", "buy", 3), swap("BIG2", "buy", 3)]))["vote"] == "yes"
    assert agents.whale(flow(base + [swap("BIG1", "buy", 6), swap("D1", "sell", 8), swap("D2", "sell", 9)]))["vote"] == "no"
    assert agents.whale(flow(base + [swap("BIG1", "buy", 6)]))["vote"] == "abstain"  # one whale is not enough


def test_key_from_helius_rpc_url(monkeypatch):
    monkeypatch.setattr(helius, "CONFIG", dataclasses.replace(
        helius.CONFIG, solana_rpc_url="https://mainnet.helius-rpc.com/?api-key=k123"))
    assert helius.api_key() == "k123"
    monkeypatch.setattr(helius, "CONFIG", dataclasses.replace(
        helius.CONFIG, solana_rpc_url="https://api.mainnet-beta.solana.com"))
    assert helius.api_key() is None


def test_no_key_abstains_without_network(good, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no network without a key")
    monkeypatch.setattr(httpx.AsyncClient, "post", boom)
    f, why = asyncio.run(agents.swap_flow(good))
    assert f is None and "Helius-key" in why


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.mark.parametrize("resp", [_Resp(429, {}), _Resp(200, ValueError("x")), _Resp(200, {"data": "?"}),
                                  httpx.ConnectError("boom https://mainnet.helius-rpc.com/?api-key=SECRET")])
def test_errors_abstain_and_never_leak_key(good, monkeypatch, caplog, resp):
    monkeypatch.setenv("HELIUS_API_KEY", "SECRET")
    seen = {}

    async def post(self, url, params=None, json=None, timeout=None):
        seen.update(url=url, params=params, body=json)
        if isinstance(resp, Exception):
            raise resp
        return resp
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    c = dataclasses.replace(good, pool_address="POOLX")
    v = {x["agent"]: x for x in asyncio.run(agents.run_all(c, {}))}
    assert v["ALPHA"]["vote"] == v["WHALE"]["vote"] == "abstain"
    assert v["ALPHA"]["note"].startswith("Helius fout") and "SECRET" not in v["ALPHA"]["note"]
    assert seen["body"]["address"] == "POOLX" and seen["params"] == {"api-key": "SECRET"}
    assert "SECRET" not in caplog.text
    with pytest.raises(helius.HeliusError) as e:
        asyncio.run(helius.pool_history("POOLX"))
    assert "SECRET" not in str(e.value) and "helius-rpc" not in str(e.value)


def test_run_all_uses_one_call_for_both(good, monkeypatch):
    monkeypatch.setenv("HELIUS_API_KEY", "k")
    calls = []

    async def hist(pool, limit=100):
        calls.append(pool)
        return [swap(f"w{i}", "buy", 0.5) for i in range(40)] + [swap("B1", "buy", 6), swap("B2", "buy", 7)]
    monkeypatch.setattr(helius, "pool_history", hist)
    v = {x["agent"]: x for x in asyncio.run(agents.run_all(dataclasses.replace(good, pool_address="P"), {}))}
    assert calls == ["P"]
    assert v["ALPHA"]["vote"] == "yes" and v["WHALE"]["vote"] == "yes"
