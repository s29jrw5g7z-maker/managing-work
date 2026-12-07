"""Analyst: scores a candidate 0-1 against the frozen snapshot. Uses Claude
when ANTHROPIC_API_KEY is set; otherwise falls back to a deterministic
heuristic scorer so the pipeline still runs without an LLM key. The LLM
never fetches its own data -- it only sees the snapshot dict it's given."""
from __future__ import annotations

import json
import logging

from ..candidate import Candidate
from ..config import CONFIG

logger = logging.getLogger("grokbot.analyst")

MODEL = "claude-sonnet-5-5"

SYSTEM_PROMPT = """You are the Analyst in a Solana memecoin trading desk. You are given a \
single frozen JSON snapshot of one token that has already passed hard kill-rule \
filters (mint/freeze authority revoked, liquidity floor, holder concentration, LP lock). \
Score it 0.0-1.0 on momentum/quality using ONLY the fields given -- never invent data. \
Respond with strict JSON: {"score": <float 0-1>, "rationale": "<one sentence>", \
"strengths": ["..."], "concerns": ["..."]}"""


def _heuristic_score(c: Candidate) -> dict:
    """Used only when no ANTHROPIC_API_KEY is configured."""
    score = 0.5
    concerns = []
    strengths = []
    turnover = c.turnover_ratio or 0.0
    if turnover > 0.5:
        score += 0.15
        strengths.append(f"turnover_ratio={turnover:.2f} shows active trading")
    else:
        concerns.append(f"turnover_ratio={turnover:.2f} is low")
    if c.buys_h1 and c.sells_h1 and c.buys_h1 > c.sells_h1 * 1.2:
        score += 0.15
        strengths.append(f"buys_h1={c.buys_h1} > sells_h1={c.sells_h1}")
    elif c.buys_h1 and c.sells_h1 and c.sells_h1 > c.buys_h1 * 1.2:
        score -= 0.15
        concerns.append(f"sells_h1={c.sells_h1} > buys_h1={c.buys_h1}")
    if c.liquidity_usd and c.liquidity_usd > CONFIG.min_liquidity_usd * 3:
        score += 0.1
        strengths.append(f"liquidity_usd={c.liquidity_usd:.0f} comfortably above floor")
    score = max(0.0, min(1.0, score))
    return {
        "score": score,
        "rationale": "Heuristic score (no ANTHROPIC_API_KEY configured).",
        "strengths": strengths,
        "concerns": concerns,
    }


async def run(candidate: Candidate) -> dict:
    if not CONFIG.anthropic_api_key:
        return _heuristic_score(candidate)

    import anthropic

    client = anthropic.AsyncAnthropic(api_key=CONFIG.anthropic_api_key)
    snapshot = candidate.to_snapshot()
    try:
        response = await client.messages.create(
            model=MODEL,
            max_tokens=500,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": json.dumps(snapshot)}],
        )
        text = response.content[0].text
        result = json.loads(text)
        result["score"] = max(0.0, min(1.0, float(result["score"])))
        return result
    except Exception as exc:  # noqa: BLE001
        logger.warning("analyst LLM call failed for %s, falling back to heuristic: %s", candidate.mint, exc)
        return _heuristic_score(candidate)
