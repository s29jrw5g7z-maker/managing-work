"""Bear: raises exactly three on-chain-grounded objections, each citing a
concrete snapshot field, a threshold, and a direction. Python -- not the
LLM's own say-so -- decides whether each objection is rebutted by checking
the cited field against the frozen snapshot directly. Any unrebutted
objection vetoes the trade regardless of the Analyst's score."""
from __future__ import annotations

import logging

from .. import llm
from ..candidate import Candidate
from ..config import CONFIG

logger = logging.getLogger("grokbot.bear")

SCHEMA = {
    "type": "object",
    "properties": {
        "objections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"},
                    "field": {"type": "string"},
                    "threshold": {"type": "number"},
                    "direction": {"type": "string", "enum": ["above", "below"]},
                },
                "required": ["reason", "field", "threshold", "direction"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["objections"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are the Bear in a Solana memecoin trading desk's debate. Given a frozen \
JSON snapshot of a token, raise exactly three skeptical, on-chain-grounded objections. \
Each objection MUST cite one field present in the snapshot verbatim, a threshold, and a \
direction ("above" or "below"). Return exactly 3 objections. Only use fields that appear in the snapshot. If a field is null, \
do not cite it."""

def _check_objection(obj: dict, snapshot: dict) -> bool:
    """Returns True if the objection is REBUTTED (the actual data does not
    bear it out), False if it stands UNREBUTTED (the data confirms the
    risk)."""
    field = obj.get("field")
    threshold = obj.get("threshold")
    direction = obj.get("direction")
    if field not in snapshot or snapshot[field] is None or threshold is None:
        # Can't verify against real data -> treat as rebutted-by-absence is
        # unsafe; instead treat an unverifiable citation as UNREBUTTED so an
        # LLM can't dodge the veto by citing a bogus field.
        return False
    value = snapshot[field]
    try:
        value = float(value)
        threshold = float(threshold)
    except (TypeError, ValueError):
        return False
    if direction == "above":
        return not (value > threshold)  # rebutted if value does NOT exceed threshold
    if direction == "below":
        return not (value < threshold)
    return False


async def run(candidate: Candidate, analyst_result: dict) -> dict:
    snapshot = candidate.to_snapshot()
    objections = None

    if CONFIG.anthropic_api_key:
        try:
            parsed = await llm.ask_json(SYSTEM_PROMPT, {"snapshot": snapshot, "analyst": analyst_result}, SCHEMA)
            objections = parsed.get("objections")
        except llm.LLMUnavailable as exc:
            logger.warning("bear LLM call failed for %s, using fallback objections: %s", candidate.mint, exc)
        if objections is not None and len(objections) != 3:
            # Fewer objections would mean fewer chances to veto: use the fixed three instead.
            logger.warning("bear returned %d objections for %s, using fallback objections",
                           len(objections), candidate.mint)
            objections = None

    if not objections:
        objections = [
            {"reason": "Low liquidity relative to a comfortable margin above the floor.",
             "field": "liquidity_usd", "threshold": CONFIG.min_liquidity_usd * 2, "direction": "below"},
            {"reason": "Low turnover suggests thin, easily-moved order books.",
             "field": "turnover_ratio", "threshold": 0.2, "direction": "below"},
            {"reason": "Sell count approaching or exceeding buy count signals waning demand.",
             "field": "sells_h1", "threshold": candidate.buys_h1 or 0, "direction": "above"},
        ]

    results = []
    unrebutted = 0
    for obj in objections[:3]:
        rebutted = _check_objection(obj, snapshot)
        if not rebutted:
            unrebutted += 1
        results.append({**obj, "rebutted": rebutted})

    return {"objections": results, "unrebutted_count": unrebutted}
