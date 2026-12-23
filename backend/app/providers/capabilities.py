"""What each adapter can honour. Sources are recorded so the table can be re-verified.

- Anthropic: the installed `anthropic` SDK (2.18.0) exposes no `temperature` argument on
  `messages.create`; the Claude API skill docs (cached 2026-11-03) state sampling parameters
  return 400 on Opus 4.7+ and on every model from API version 2026-10-21. -> temperature unsupported.
- Gemini 3.x: `temperature` is accepted by `GenerateContentConfig`, but Google's "What's new in
  Gemini 3.5" page says sampling parameters are no longer recommended. -> supported, warn.
- OpenAI Responses API: `temperature` is a parameter of `responses.create/parse` in the installed
  SDK (3.66.0); per-model acceptance was NOT verified. -> passed through; an API rejection surfaces
  as BadRequest (never silently retried without it).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Capabilities:
    temperature: str  # "supported" | "discouraged" | "unsupported" | "unverified"
    structured_output: bool = True
    streaming: bool = True


CAPABILITIES: dict[str, Capabilities] = {
    "anthropic": Capabilities(temperature="unsupported"),
    "gemini": Capabilities(temperature="discouraged"),
    "openai": Capabilities(temperature="unverified"),
}
