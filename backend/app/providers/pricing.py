"""Configured prices (USD per 1M tokens). Only prices read from an official page are listed,
with the source and retrieval date. Unlisted models -> cost None ("unavailable"), never guessed.
Re-verify before any paid run; the Stage 4 estimator shows these values to the user first.
"""
from __future__ import annotations

from dataclasses import dataclass

from .types import TokenUsage


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float
    cached_input_per_mtok: float | None
    source: str
    retrieved: str


PRICES: dict[tuple[str, str], Price] = {
    ("anthropic", "claude-opus-5-5"): Price(4.00, 20.00, 0.20, "Claude API skill model table (cached 2026-11-03)", "2026-12-09"),
    ("anthropic", "claude-sonnet-5-5"): Price(2.00, 10.00, 0.10, "Claude API skill model table (cached 2026-11-03)", "2026-12-09"),
    ("anthropic", "claude-haiku-5-5"): Price(0.10, 0.50, None, "https://platform.claude.com/docs/en/about-claude/pricing; <=100K-token prompts ($0.50/$2.50 above)", "2026-12-09"),
    ("openai", "gpt-6.2-astra"): Price(8.00, 40.00, 0.40, "https://developers.openai.com/api/docs/pricing (Standard)", "2026-12-09"),
    ("openai", "gpt-6.2-sol"): Price(2.00, 10.00, 0.10, "https://developers.openai.com/api/docs/pricing (Standard)", "2026-12-09"),
    ("gemini", "gemini-3.6-flash"): Price(1.50, 7.50, None, "https://ai.google.dev/gemini-api/docs/generate-content/whats-new-gemini-3.6 (stored copy 2026-11-01)", "2026-12-09"),
    ("gemini", "gemini-3.5-flash-lite"): Price(0.30, 2.50, None, "https://ai.google.dev/gemini-api/docs/generate-content/whats-new-gemini-3.6 (stored copy 2026-11-01)", "2026-12-09"),
    # Older-generation Flash-Lite rows from the pricing page (stored copy, retrieval date not shown). The same page
    # lists a free tier for both; free-tier content is used by Google to improve its products.
    ("gemini", "gemini-3.1-flash-lite"): Price(0.25, 1.50, None, "https://ai.google.dev/gemini-api/docs/pricing (stored copy, date unknown)", "2026-12-09"),
    ("gemini", "gemini-2.5-flash-lite"): Price(0.10, 0.40, None, "https://ai.google.dev/gemini-api/docs/pricing (stored copy, date unknown; text input rate); ID, structured output and no deprecation confirmed on docs/models/gemini-2.5-flash-lite (stored copy 2026-11-02)", "2026-12-09"),
}


def estimate_cost(provider: str, model: str, usage: TokenUsage) -> float | None:
    price = PRICES.get((provider, model))
    if price is None or usage.input_tokens is None or usage.output_tokens is None:
        return None
    cached = usage.cached_input_tokens or 0
    if cached and price.cached_input_per_mtok is None:
        return None  # cannot price cached tokens reliably
    uncached = usage.input_tokens - cached
    cost = uncached * price.input_per_mtok + usage.output_tokens * price.output_per_mtok
    if cached:
        cost += cached * price.cached_input_per_mtok  # type: ignore[operator]
    return round(cost / 1_000_000, 8)
