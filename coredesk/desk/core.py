"""The core: counts the eight votes and decides. Python decides, not an LLM.

Buy only when no agent votes no and at least MIN_AGREE agents vote yes. If
an Anthropic key is set, Claude reads the same data afterwards and may only
add a veto; it can never turn a no into a yes. If Claude is unreachable,
refuses or answers badly while a key is set, the core rejects (fail
closed)."""
from __future__ import annotations

from . import llm
from .candidate import Candidate
from .config import CONFIG

CLAUDE_SYSTEM = (
    "You review one Solana memecoin trade that eight rule-based agents and a "
    "hard safety guard already approved. You can only block it. Look for "
    "concrete red flags in the data (thin or one-sided trading, signs of "
    "wash trading, a spike that already reversed, anything that suggests a "
    "rug). If the data shows a concrete problem, set veto to true and name it. "
    "Otherwise set veto to false. Do not block for the general risk of "
    "memecoins; that is known."
)
CLAUDE_SCHEMA = {
    "type": "object",
    "properties": {
        "veto": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["veto", "reason"],
    "additionalProperties": False,
}


def tally(votes: list[dict]) -> dict:
    yes = [v["agent"] for v in votes if v["vote"] == "yes"]
    no = [v["agent"] for v in votes if v["vote"] == "no"]
    return {"yes": yes, "no": no, "agree": len(yes), "of": len(votes)}


def rule_decision(votes: list[dict]) -> tuple[bool, str]:
    t = tally(votes)
    if t["no"]:
        return False, f"nee van {', '.join(t['no'])}"
    if t["agree"] < CONFIG.min_agree:
        return False, f"{t['agree']}/{t['of']} eens, minimaal {CONFIG.min_agree}"
    return True, f"{t['agree']}/{t['of']} agents eens"


async def claude_check(c: Candidate, ev: dict, votes: list[dict]) -> tuple[bool, str]:
    """(allowed, note). Without a key Claude is simply not part of the desk."""
    if not CONFIG.anthropic_api_key:
        return True, "Claude niet gekoppeld"
    payload = {"token": c.to_snapshot(), "guard_evidence": ev, "votes": votes}
    try:
        out = await llm.ask_json(CLAUDE_SYSTEM, payload, CLAUDE_SCHEMA)
    except llm.LLMUnavailable as exc:
        return False, f"Claude niet bereikbaar ({exc}), dus geen koop"
    if not isinstance(out.get("veto"), bool):
        return False, "Claude gaf geen geldig antwoord, dus geen koop"
    if out["veto"]:
        return False, f"Claude veto: {str(out.get('reason', ''))[:200]}"
    return True, "Claude: geen bezwaar"


async def decide(c: Candidate, ev: dict, votes: list[dict]) -> dict:
    ok, why = rule_decision(votes)
    result = {"buy": False, "why": why, **tally(votes)}
    if not ok:
        return result
    allowed, note = await claude_check(c, ev, votes)
    result["claude"] = note
    if not allowed:
        result["why"] = note
        return result
    result["buy"] = True
    return result
