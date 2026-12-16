"""Optional AI advisory review of an opportunity using Claude.

Design constraints (see SECURITY_PLAN.md):
- Receives ONLY numeric / structured facts produced by our own agents — no token names,
  descriptions, URLs or other attacker-controlled free text (prompt-injection surface).
- Output is constrained by a JSON schema and validated with Pydantic.
- It can only VETO (downgrade) an opportunity. It can never raise a score, approve a trade,
  or touch risk limits. If it fails for any reason the deterministic pipeline continues
  and the failure is logged (`ai_review.status = "unavailable"`).
"""
from __future__ import annotations

import json
import logging
from typing import Any

import anthropic
from pydantic import BaseModel, Field, ValidationError

log = logging.getLogger(__name__)

SYSTEM = (
    "You are a cautious risk reviewer for a Solana token trading system. You receive numeric "
    "market and on-chain security facts that were computed by deterministic agents. Identify "
    "concrete red flags in the numbers (e.g. extreme parabolic moves, thin liquidity relative to "
    "volume, concentration, one-sided order flow, inconsistent data). Recommend a veto only when "
    "the facts show a specific, material concern. Never claim a token is safe. Never invent data "
    "that is not in the input; if a field is null, treat it as unknown."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "veto": {"type": "boolean"},
        "concerns": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["veto", "concerns", "summary"],
    "additionalProperties": False,
}


class AdvisorOutput(BaseModel):
    veto: bool
    concerns: list[str] = Field(default_factory=list, max_length=10)
    summary: str = Field(max_length=2000)


class ClaudeAdvisor:
    def __init__(self, model: str, client: anthropic.AsyncAnthropic | None = None) -> None:
        self.model = model
        # Zero-arg client resolves ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = client or anthropic.AsyncAnthropic(max_retries=2, timeout=60.0)

    async def review(self, facts: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                system=SYSTEM,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": "Facts (JSON):\n" + json.dumps(facts, default=str, sort_keys=True)}],
            )
        except anthropic.AuthenticationError:
            return {"status": "unavailable", "error": "authentication failed (set ANTHROPIC_API_KEY or run `ant auth login`)"}
        except anthropic.RateLimitError:
            return {"status": "unavailable", "error": "rate limited"}
        except anthropic.APIStatusError as e:
            return {"status": "unavailable", "error": f"API error {e.status_code}"}
        except anthropic.APIConnectionError:
            return {"status": "unavailable", "error": "connection error"}
        except anthropic.AnthropicError as e:  # credentials missing etc.
            return {"status": "unavailable", "error": type(e).__name__}

        if resp.stop_reason == "refusal":
            return {"status": "unavailable", "error": "model declined"}
        text = "".join(getattr(b, "text", "") for b in resp.content if b.type == "text")
        try:
            out = AdvisorOutput.model_validate_json(text)
        except ValidationError:
            return {"status": "unavailable", "error": "invalid structured output"}
        return {"status": "ok", "model": resp.model, **out.model_dump()}
