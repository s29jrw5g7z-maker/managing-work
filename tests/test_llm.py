import asyncio
import dataclasses
import json
from types import SimpleNamespace

from grokbot import llm
from grokbot.agents import analyst, bear
from grokbot.config import CONFIG

THREE = [{"reason": "r", "field": "liquidity_usd", "threshold": 1, "direction": "below"}] * 3


def fake_response(text, stop_reason="end_turn"):
    content = [SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)]
    return SimpleNamespace(content=content, stop_reason=stop_reason)


def install(monkeypatch, response=None, error=None):
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return response

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "_client", lambda: client)
    monkeypatch.setattr(llm, "CONFIG", dataclasses.replace(CONFIG, anthropic_api_key="test"))
    for mod in (analyst, bear):
        monkeypatch.setattr(mod, "CONFIG", dataclasses.replace(CONFIG, anthropic_api_key="test"))
    return calls


def test_text_block_after_thinking_block_is_used(monkeypatch, good_candidate):
    calls = install(monkeypatch, fake_response(json.dumps(
        {"score": 0.9, "rationale": "x", "strengths": [], "concerns": []})))
    result = asyncio.run(analyst.run(good_candidate))
    assert result["score"] == 0.9
    sent = calls[0]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["fallbacks"] == "default"
    assert "thinking" not in sent


def test_refusal_falls_back_to_heuristic(monkeypatch, good_candidate):
    install(monkeypatch, fake_response("", stop_reason="refusal"))
    result = asyncio.run(analyst.run(good_candidate))
    assert result["rationale"].startswith("Heuristic")


def test_api_error_falls_back(monkeypatch, good_candidate):
    install(monkeypatch, error=RuntimeError("529 overloaded"))
    result = asyncio.run(bear.run(good_candidate, {"score": 0.7}))
    assert len(result["objections"]) == 3


def test_bear_with_too_few_objections_uses_fixed_three(monkeypatch, good_candidate):
    install(monkeypatch, fake_response(json.dumps({"objections": THREE[:1]})))
    result = asyncio.run(bear.run(good_candidate, {"score": 0.7}))
    assert len(result["objections"]) == 3
    assert result["objections"][0]["field"] == "liquidity_usd"
    assert result["objections"][1]["field"] == "turnover_ratio"


def test_bear_uses_llm_objections_but_python_decides(monkeypatch, good_candidate):
    install(monkeypatch, fake_response(json.dumps({"objections": THREE})))
    result = asyncio.run(bear.run(good_candidate, {"score": 0.7}))
    # liquidity 100k is not below 1, so every objection is rebutted by the data
    assert result["unrebutted_count"] == 0
