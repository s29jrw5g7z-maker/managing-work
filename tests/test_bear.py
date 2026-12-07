import asyncio

from grokbot.agents import bear

SNAPSHOT = {"liquidity_usd": 50_000.0, "turnover_ratio": 2.0, "sells_h1": 10, "price_usd": None}


def obj(field, threshold, direction):
    return {"reason": "r", "field": field, "threshold": threshold, "direction": direction}


def test_objection_confirmed_by_data_is_unrebutted():
    assert bear._check_objection(obj("liquidity_usd", 80_000, "below"), SNAPSHOT) is False


def test_objection_contradicted_by_data_is_rebutted():
    assert bear._check_objection(obj("turnover_ratio", 0.2, "below"), SNAPSHOT) is True
    assert bear._check_objection(obj("sells_h1", 50, "above"), SNAPSHOT) is True


def test_unknown_or_null_field_cannot_dodge_the_veto():
    assert bear._check_objection(obj("made_up_field", 1, "above"), SNAPSHOT) is False
    assert bear._check_objection(obj("price_usd", 1, "above"), SNAPSHOT) is False


def test_bad_direction_or_threshold_counts_as_unrebutted():
    assert bear._check_objection(obj("liquidity_usd", 1, "sideways"), SNAPSHOT) is False
    assert bear._check_objection(obj("liquidity_usd", "lots", "below"), SNAPSHOT) is False


def test_fallback_debate_counts_unrebutted(good_candidate):
    result = asyncio.run(bear.run(good_candidate, {"score": 0.7}))
    assert len(result["objections"]) == 3
    assert result["unrebutted_count"] == sum(not o["rebutted"] for o in result["objections"])
