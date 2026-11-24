"""Provider-independent request/result types. Unavailable metadata stays None (never invented)."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class LLMRequest(BaseModel):
    model: str
    system: str | None = None
    messages: list[ChatMessage]
    max_output_tokens: int = 1024
    temperature: float | None = None
    # Free-form provider-neutral reasoning effort hint ("low"|"medium"|"high"); adapters map or reject.
    reasoning_effort: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)


class FinishReason(str, Enum):
    STOP = "stop"
    MAX_TOKENS = "max_tokens"
    REFUSAL = "refusal"
    SAFETY = "safety"
    OTHER = "other"
    UNKNOWN = "unknown"


class TokenUsage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_input_tokens: int | None = None


class LLMResult(BaseModel):
    provider: str
    requested_model: str
    actual_model: str | None = None
    text: str | None = None
    parsed: Any = None
    finish_reason: FinishReason = FinishReason.UNKNOWN
    usage: TokenUsage = Field(default_factory=TokenUsage)
    duration_ms: float | None = None
    request_id: str | None = None
    retry_count: int = 0
    estimated_cost_usd: float | None = None
    dropped_params: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
