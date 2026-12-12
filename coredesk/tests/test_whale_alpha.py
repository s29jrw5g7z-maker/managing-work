"""WHALE and ALPHA: swaps from GeckoTerminal (since 2026-12-11; the old Helius
parser is kept and still tested), votes, and that an error means abstain, never a yes."""
import asyncio
import dataclasses

import httpx
import pytest

from desk import agents, helius, swaps
from desk.sources import geckoterminal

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


def gt(wallet, kind, sol, t="2026-12-11T10:00:00Z", mint=MINT, anomalous=False):
    """One GeckoTerminal trade row."""
    a = {"tx_from_address": wallet, "kind": kind, "block_timestamp": t, "is_anomalous": anomalous}
    if kind == "buy":
        a.update(from_token_address=W, to_token_address=mint, from_token_amount=str(sol), to_token_amount="5")
    else:
        a.update(from_token_address=mint, to_token_address=W, from_token_amount="5", to_token_amount=str(sol))
    return {"type": "trade", "attributes": a}


def test_gecko_trades_flow():
    rows = [gt("A", "buy", 2.0, "2026-12-11T10:01:00Z"), gt("A", "buy", 1.0), gt("B", "sell", 1.5),
            gt("C", "buy", 9.0, anomalous=True), gt("D", "buy", 0.0001), gt("E", "buy", 4.0, mint="OTHER"),
            {"attributes": {"kind": "buy"}}]
    f = swaps.flow_from_trades(rows, MINT)
    assert f.swaps == 3 and f.span_s == 60
    assert f.buys == {"A": 3.0} and f.sells == {"B": 1.5}
    assert swaps.flow_from_trades(rows, MINT, limit=1).swaps == 1


def test_gecko_failure_abstains(good, monkeypatch):
    async def busy(pool):
        raise geckoterminal.Backoff("paused")
    monkeypatch.setattr(geckoterminal, "trades", busy)
    v = {x["agent"]: x for x in asyncio.run(agents.run_all(dataclasses.replace(good, pool_address="P"), {}))}
    assert v["ALPHA"]["vote"] == v["WHALE"]["vote"] == "abstain"
    assert v["ALPHA"]["note"] == "swapdata fout (429, even pauze)"


def test_no_helius_needed(good, monkeypatch):
    monkeypatch.delenv("HELIUS_API_KEY", raising=False)

    def boom(*a, **k):
        raise AssertionError("Helius is no longer asked")
    monkeypatch.setattr(httpx.AsyncClient, "post", boom)
    f, why = asyncio.run(agents.swap_flow(dataclasses.replace(good, pool_address="P")))
    assert f is None and why.startswith("swapdata fout")


def test_run_all_uses_one_call_for_both(good, monkeypatch):
    calls = []

    async def trades(pool):
        calls.append(pool)
        return [gt(f"w{i}", "buy", 0.5) for i in range(40)] + [gt("B1", "buy", 6), gt("B2", "buy", 7)]
    monkeypatch.setattr(geckoterminal, "trades", trades)
    v = {x["agent"]: x for x in asyncio.run(agents.run_all(dataclasses.replace(good, pool_address="P"), {}))}
    assert calls == ["P"]
    assert v["ALPHA"]["vote"] == "yes" and v["WHALE"]["vote"] == "yes"
