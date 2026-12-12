"""One place for Claude calls. The Analyst and Bear send a frozen JSON
payload and get back JSON that matches a schema (structured outputs), so
there is no free-text parsing. Any refusal, truncation or API error raises
LLMUnavailable and the caller uses its Python fallback."""
from __future__ import annotations

import json

from .config import CONFIG

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000


class LLMUnavailable(Exception):
    pass


def _client():
    import anthropic

    return anthropic.AsyncAnthropic(api_key=CONFIG.anthropic_api_key)


async def ask_json(system: str, payload: dict, schema: dict) -> dict:
    if not CONFIG.anthropic_api_key:
        raise LLMUnavailable("ANTHROPIC_API_KEY not set")
    try:
        response = await _client().beta.messages.create(
            model=CONFIG.claude_model,
            max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={
                "effort": CONFIG.claude_effort,
                "format": {"type": "json_schema", "schema": schema},
            },
            system=system,
            messages=[{"role": "user", "content": json.dumps(payload)}],
        )
    except Exception as exc:  # noqa: BLE001  any API/network error fails closed to the fallback
        raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc

    if response.stop_reason in ("refusal", "max_tokens"):
        raise LLMUnavailable(f"stop_reason={response.stop_reason}")
    # With thinking on, the first block can be a thinking block: take the text block.
    text = next((b.text for b in response.content if b.type == "text"), None)
    if text is None:
        raise LLMUnavailable("no text block in response")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMUnavailable(f"invalid JSON: {exc}") from exc
