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


def test_copy_wallets(fakes, good):
    with open(os.environ["COPY_WALLETS_PATH"], "w") as f:
        f.write("# comment\nWALLET1\nWALLET2  # note\n")
    assert agents.load_copy_wallets() == ["WALLET1", "WALLET2"]
    assert votes(good)["COPY"]["vote"] == "abstain"
    fakes["copy_balance"] = 5
    assert votes(good)["COPY"] == {"agent": "COPY", "vote": "yes", "note": "2/2 gevolgde wallets erin"}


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
