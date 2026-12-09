import asyncio
import dataclasses
import os

import pytest

from desk import agents, core, llm, scout

EV = {"top10_pct": 10.0, "largest_holder_pct": 1.0, "dev_pct": 0.0, "bundle_pct": 0.0}


def votes(c, ev=EV):
    return {v["agent"]: v for v in asyncio.run(agents.run_all(c, ev))}


def test_eight_agents_vote_in_order(good):
    out = asyncio.run(agents.run_all(good, EV))
    assert [v["agent"] for v in out] == agents.AGENTS


def test_good_coin_gets_four_yes(good):
    v = votes(good)
    assert {a for a, x in v.items() if x["vote"] == "yes"} == {"FEED", "SURGE", "HOLD", "DEV"}
    assert v["ALPHA"]["vote"] == v["WHALE"]["vote"] == "abstain"
    assert "niet gekoppeld" in v["ALPHA"]["note"]


def test_rank_uses_trending(good):
    scout.TRENDING_RANK["MINT1"] = 3
    assert votes(good)["RANK"] == {"agent": "RANK", "vote": "yes", "note": "trending #3"}


def test_surge_and_feed_can_say_no(good):
    v = votes(dataclasses.replace(good, volume_m5_usd=1_000, buys_h1=10, sells_h1=40))
    assert v["SURGE"]["vote"] == "no" and v["FEED"]["vote"] == "no"


def test_missing_data_abstains_never_yes(good):
    v = votes(dataclasses.replace(good, volume_m5_usd=None, buys_h1=None), {})
    assert all(x["vote"] == "abstain" for x in v.values())


def test_copy_wallets(fakes, good, monkeypatch):
    with open(os.environ["COPY_WALLETS_PATH"], "w") as f:
        f.write("# comment\nWALLET1\nWALLET2  # note\n")
    assert agents.load_copy_wallets() == ["WALLET1", "WALLET2"]
    assert votes(good)["COPY"]["vote"] == "abstain"
    fakes["copy_balance"] = 5
    bought = {"WALLET1": True, "WALLET2": False}

    async def fake_bought(owner, mint):
        return bought[owner]

    monkeypatch.setattr(agents.rpc, "wallet_bought", fake_bought)
    from desk.infra import http
    http.reset()                                    # holdings are cached for 30 s
    assert votes(good)["COPY"] == {"agent": "COPY", "vote": "yes",
                                   "note": "1/2 gevolgde wallets kochten erin, 1 niet zelf gekocht (genegeerd)"}
    bought["WALLET1"] = False                       # both only received it: an airdrop is not a yes
    agents.BOUGHT.clear()
    assert votes(good)["COPY"]["vote"] == "abstain"


def test_copy_one_unreadable_wallet_does_not_sink_the_vote(fakes, good, monkeypatch):
    with open(os.environ["COPY_WALLETS_PATH"], "w") as f:
        f.write("WALLET1\nWALLET2\n")

    async def accounts(owner):
        if owner == "WALLET2":
            raise agents.rpc.RPCError("RPC getTokenAccountsByOwner: HTTP 429")
        return [{"address": "A", "mint": "MINT1", "amount": 5, "program": "x", "ui": 0.0}]

    async def yes(owner, mint):
        return True
    monkeypatch.setattr(agents.rpc, "get_token_accounts", accounts)
    monkeypatch.setattr(agents.rpc, "wallet_bought", yes)
    assert votes(good)["COPY"] == {"agent": "COPY", "vote": "yes",
                                   "note": "1/1 gevolgde wallets kochten erin, 1 niet te lezen"}


def test_copy_all_unreadable_abstains_with_reason(fakes, good):
    with open(os.environ["COPY_WALLETS_PATH"], "w") as f:
        f.write("WALLET1\n")
    fakes["rpc_error"] = agents.rpc.RPCError("RPC getTokenAccountsByOwner: HTTP 429")
    v = votes(good)["COPY"]
    assert v["vote"] == "abstain" and v["note"].startswith("RPC fout")


def test_bought_in_tx_tells_a_buy_from_an_airdrop():
    from desk.rpc import bought_in_tx
    W, M = "WALLET", "MINT"

    def tx(payer, pre_sol, post_sol, got=True):
        bal = lambda amt: [{"mint": M, "owner": W, "uiTokenAmount": {"amount": str(amt)}}]
        return {"transaction": {"message": {"accountKeys": [{"pubkey": payer}]}},
                "meta": {"err": None, "fee": 5000, "preBalances": [pre_sol], "postBalances": [post_sol],
                         "preTokenBalances": bal(0), "postTokenBalances": bal(100 if got else 0)}}

    assert bought_in_tx(tx(W, 1_000_000_000, 900_000_000), W, M)            # paid 0.1 SOL: a buy
    assert not bought_in_tx(tx("SCAMMER", 1_000_000_000, 900_000_000), W, M)  # someone else paid: airdrop
    assert not bought_in_tx(tx(W, 1_000_000_000, 999_990_000), W, M)        # only the fee: no purchase
    assert not bought_in_tx(tx(W, 1_000_000_000, 900_000_000, got=False), W, M)
    assert not bought_in_tx(None, W, M)


def V(**kw):
    return [{"agent": a, "vote": kw.get(a, "abstain"), "note": ""} for a in agents.AGENTS]


def test_rule_decision():
    assert core.rule_decision(V(FEED="yes", SURGE="yes", HOLD="yes", DEV="yes"))[0] is True
    assert core.rule_decision(V(FEED="yes", SURGE="yes", HOLD="yes"))[0] is False
    ok, why = core.rule_decision(V(FEED="yes", SURGE="yes", HOLD="yes", DEV="yes", RANK="no"))
    assert not ok and "RANK" in why


def _with_key(monkeypatch):
    monkeypatch.setattr(core, "CONFIG", dataclasses.replace(core.CONFIG, anthropic_api_key="test"))


def test_claude_can_only_veto(monkeypatch, good):
    _with_key(monkeypatch)
    called = []

    async def fake(system, payload, schema):
        called.append(payload)
        return {"veto": True, "reason": "wash trading"}

    monkeypatch.setattr(llm, "ask_json", fake)
    yes4 = V(FEED="yes", SURGE="yes", HOLD="yes", DEV="yes")
    d = asyncio.run(core.decide(good, EV, yes4))
    assert d["buy"] is False and "wash trading" in d["why"]
    # Claude is never even asked when the rules already say no.
    called.clear()
    d = asyncio.run(core.decide(good, EV, V(FEED="yes")))
    assert d["buy"] is False and called == []


def test_claude_failure_with_key_fails_closed(monkeypatch, good):
    _with_key(monkeypatch)

    async def boom(*a):
        raise llm.LLMUnavailable("stop_reason=refusal")

    monkeypatch.setattr(llm, "ask_json", boom)
    d = asyncio.run(core.decide(good, EV, V(FEED="yes", SURGE="yes", HOLD="yes", DEV="yes")))
    assert d["buy"] is False and "niet bereikbaar" in d["why"]


@pytest.mark.parametrize("answer", [{"veto": "no", "reason": ""}, {}])
def test_claude_bad_answer_fails_closed(monkeypatch, good, answer):
    _with_key(monkeypatch)

    async def bad(*a):
        return answer

    monkeypatch.setattr(llm, "ask_json", bad)
    assert asyncio.run(core.decide(good, EV, V(FEED="yes", SURGE="yes", HOLD="yes", DEV="yes")))["buy"] is False


def test_no_key_means_rules_alone(good):
    d = asyncio.run(core.decide(good, EV, V(FEED="yes", SURGE="yes", HOLD="yes", DEV="yes")))
    assert d["buy"] is True and d["claude"] == "Claude niet gekoppeld"


def test_feed_needs_clear_buy_pressure(good):
    assert votes(dataclasses.replace(good, buys_h1=1293, sells_h1=1272))["FEED"]["vote"] == "abstain"
    assert votes(dataclasses.replace(good, buys_h1=0, sells_h1=0))["FEED"]["vote"] == "abstain"


def test_helius_counts_swaps_paid_in_native_sol():
    from desk import helius
    mint, payer = "CoinMint", "Trader"
    buy = {"feePayer": payer, "tokenTransfers": [{"mint": mint, "toUserAccount": payer, "fromUserAccount": "Pool",
                                                  "rawTokenAmount": 1000}],
           "nativeTransfers": [{"fromUserAccount": payer, "toUserAccount": "Pool", "amount": 2_500_000_000}]}
    sell = {"feePayer": payer, "tokenTransfers": [{"mint": mint, "fromUserAccount": payer, "toUserAccount": "Pool",
                                                   "rawTokenAmount": 1000}],
            "accountData": [{"account": payer, "nativeBalanceChange": 1_200_000_000}]}
    dust = {"feePayer": payer, "tokenTransfers": [{"mint": mint, "toUserAccount": payer, "rawTokenAmount": 5}],
            "accountData": [{"account": payer, "nativeBalanceChange": -5000}]}  # airdrop: only the fee
    assert helius._side(buy, mint) == ("buy", payer, 2.5)
    assert helius._side(sell, mint) == ("sell", payer, 1.2)
    assert helius._side(dust, mint) is None


def test_one_broken_agent_abstains_and_the_rest_still_vote(good, monkeypatch):
    def boom(c):
        raise ZeroDivisionError("x")
    monkeypatch.setattr(agents, "surge", boom)
    v = votes(good)
    assert v["SURGE"] == {"agent": "SURGE", "vote": "abstain", "note": "fout: ZeroDivisionError"}
    assert v["FEED"]["vote"] == "yes" and len(v) == 8


def test_hold_and_dev_notes_explain_zero(good):
    ev = {**EV, "insider_networks": 0, "holders_total": 10871}
    v = votes(good, ev)
    assert v["DEV"]["note"] == "dev heeft niets meer (0%), geen bundels gevonden"
    assert v["HOLD"]["note"] == "top10 10.0%, grootste 1.0% (10.871 houders)"
