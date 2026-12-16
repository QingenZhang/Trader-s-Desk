"""The Claude-written monthly note (design 5, spec 10).

The note explains the verdict and never changes it. Any failure, refusal, or
mention of a rule that is not in the evidence leaves `note = None`, and the
run carries on.
"""

from __future__ import annotations

import json
import logging
from typing import Callable

from trader_desk import config

log = logging.getLogger(__name__)

SYSTEM = (
    "You write the short monthly note on a macro dashboard for one long-term US stock investor. "
    "You get this month's and last month's rule-based cycle verdicts with their rule evidence. "
    "Explain in plain language what changed since last month and which rules moved, citing the "
    "numbers given. Do not change or second-guess the verdict, do not forecast, and do not give "
    "investment advice. Use only the data provided. At most {max_words} words."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "note": {"type": "string"},
        "rules_mentioned": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["note", "rules_mentioned"],
    "additionalProperties": False,
}

NoteFn = Callable[[dict], "dict | None"]


def build_payload(current: dict, previous: dict | None) -> dict:
    """The only input the model sees: stored verdict records, no web content."""
    def slim(v: dict | None) -> dict | None:
        if v is None:
            return None
        return {k: v.get(k) for k in ("run_month", "as_of", "headline", "label", "confidence", "provisional", "evidence")}
    return {"current": slim(current), "previous": slim(previous)}


def call_claude(payload: dict) -> dict | None:
    """One Messages API call; returns {"note", "rules_mentioned"} or None."""
    import anthropic

    cfg = config.settings()["claude"]
    client = anthropic.Anthropic()  # credentials from ANTHROPIC_API_KEY or `ant auth login`
    try:
        response = client.beta.messages.create(
            model=cfg["model"],
            max_tokens=cfg["max_tokens"],
            betas=[cfg["fallback_beta"]],
            fallbacks="default",
            output_config={"effort": cfg["effort"], "format": {"type": "json_schema", "schema": SCHEMA}},
            system=SYSTEM.format(max_words=cfg["max_words"]),
            messages=[{"role": "user", "content": json.dumps(payload, default=str)}],
        )
    except anthropic.APIConnectionError as exc:
        log.warning("Claude note: connection failed: %s", exc)
        return None
    except anthropic.RateLimitError as exc:
        log.warning("Claude note: rate limited: %s", exc)
        return None
    except anthropic.APIStatusError as exc:
        log.warning("Claude note: API error %s: %s", exc.status_code, exc)
        return None
    if response.stop_reason == "refusal":
        log.warning("Claude note: refused")
        return None
    if response.stop_reason == "max_tokens":
        log.warning("Claude note: hit max_tokens")
        return None
    text = next((b.text for b in response.content if b.type == "text"), None)
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        log.warning("Claude note: response was not JSON")
        return None


def validate(result: dict | None, evidence: list[dict], max_words: int | None = None) -> str | None:
    """Keep the note only if every rule it mentions is in the evidence."""
    if not result or not isinstance(result.get("note"), str):
        return None
    known = {e["rule_id"] for e in evidence}
    mentioned = result.get("rules_mentioned") or []
    if any(r not in known for r in mentioned):
        log.warning("Claude note dropped: mentions rules not in evidence: %s", sorted(set(mentioned) - known))
        return None
    note = result["note"].strip()
    max_words = max_words or config.settings()["claude"]["max_words"]
    if len(note.split()) > max_words * 1.25:
        log.warning("Claude note dropped: %d words", len(note.split()))
        return None
    return note or None


def write_note(current: dict, previous: dict | None, fn: NoteFn | None = None) -> str | None:
    fn = fn or call_claude
    try:
        result = fn(build_payload(current, previous))
    except Exception as exc:  # the monthly run never fails because of the note
        log.warning("Claude note failed: %s", exc)
        return None
    return validate(result, current.get("evidence") or [])
