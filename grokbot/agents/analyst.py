"""Analyst: scores a candidate 0-1 against the frozen snapshot. Uses Claude
when ANTHROPIC_API_KEY is set; otherwise falls back to a deterministic
heuristic scorer so the pipeline still runs without an LLM key. The LLM
never fetches its own data -- it only sees the snapshot dict it's given."""
from __future__ import annotations

import logging

from .. import llm
from ..candidate import Candidate
from ..config import CONFIG

logger = logging.getLogger("grokbot.analyst")

SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "number"},
        "rationale": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "concerns": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "rationale", "strengths", "concerns"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are the Analyst in a Solana memecoin trading desk. You are given a \
single frozen JSON snapshot of one token that has already passed hard kill-rule \
filters (mint/freeze authority revoked, liquidity floor, 24h volume/trade-count floors, \
single-wallet and top-10 holder caps, LP lock). Score it 0.0-1.0 on momentum/quality using \
ONLY the fields given -- never invent data. Structure your reasoning around these six soft \
signals, each grounded in a snapshot field where possible:
- concentration_is_exit_risk: does holder/liquidity concentration (top10_pct, largest_holder_pct \
  from the filter evidence, mcap_liquidity_ratio) make a single exit move the price a lot?
- momentum_already_spent: is turnover_ratio/volume_m5_usd already fading relative to volume_h1_usd,
  i.e. did the move already happen?
- liquidity_fits_ticket: is liquidity_usd comfortably larger than the position size this desk would take?
- account_is_the_project: does buys_h24/sells_h24 and trades_h24 look like organic trading volume
  rather than a single wallet churning itself?
- recycled_account / dev_still_loaded: these need off-chain history the snapshot may not contain;
  if the snapshot has no such field, say so explicitly as "unverified" rather than guessing.
Return score (0.0-1.0), a one-sentence rationale, and lists of strengths and concerns."""


def _heuristic_score(c: Candidate, filter_evidence: dict | None = None) -> dict:
    """Used only when no ANTHROPIC_API_KEY is configured."""
    filter_evidence = filter_evidence or {}
    score = 0.5
    concerns = []
    strengths = []
    top10_pct = filter_evidence.get("top10_pct")
    if top10_pct is not None:
        if top10_pct < CONFIG.max_top10_holder_pct * 0.5:
            score += 0.1
            strengths.append(f"top10_pct={top10_pct:.1f} well under the {CONFIG.max_top10_holder_pct}% cap")
        else:
            concerns.append(f"top10_pct={top10_pct:.1f} close to the {CONFIG.max_top10_holder_pct}% cap "
                             f"(concentration_is_exit_risk)")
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


async def run(candidate: Candidate, filter_evidence: dict | None = None) -> dict:
    if not CONFIG.anthropic_api_key:
        return _heuristic_score(candidate, filter_evidence)

    payload = {"snapshot": candidate.to_snapshot(), "filter_evidence": filter_evidence or {}}
    try:
        result = await llm.ask_json(SYSTEM_PROMPT, payload, SCHEMA)
        result["score"] = max(0.0, min(1.0, float(result["score"])))
        return result
    except (llm.LLMUnavailable, KeyError, TypeError, ValueError) as exc:
        logger.warning("analyst LLM call failed for %s, falling back to heuristic: %s", candidate.mint, exc)
        return _heuristic_score(candidate, filter_evidence)
