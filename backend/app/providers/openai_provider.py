"""OpenAI adapter (official `openai` Python SDK, Responses API).

Verified against the installed SDK (3.66.0) and developers.openai.com structured-outputs guide:
`responses.create(..., text={"format": {"type": "json_schema", "name", "strict": True, "schema"}})`,
result text via `output_text`, `status`/`incomplete_details` for truncation, refusal content parts.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import openai

from .base import LLMProvider, RawOutcome
from .exceptions import (
    AuthenticationFailed,
    BadRequest,
    InvalidModel,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
    RateLimited,
)
from .types import FinishReason, LLMRequest, TokenUsage


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, api_key: str | None = None, *, client: Any = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client = client or openai.AsyncOpenAI(api_key=api_key, max_retries=0, timeout=self.timeout_seconds)

    def _kwargs(self, req: LLMRequest, json_schema: dict | None, schema_name: str | None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": req.model,
            "input": [m.model_dump() for m in req.messages],
            "max_output_tokens": req.max_output_tokens,
            "store": False,  # LearnTrack manages all history itself (product spec section 7)
        }
        if req.system:
            kwargs["instructions"] = req.system
        if req.temperature is not None:
            kwargs["temperature"] = req.temperature
        if req.reasoning_effort:
            kwargs["reasoning"] = {"effort": req.reasoning_effort}
        if json_schema is not None:
            kwargs["text"] = {
                "format": {"type": "json_schema", "name": schema_name or "output", "strict": True, "schema": json_schema}
            }
        return kwargs

    async def _call(self, request: LLMRequest, json_schema: dict | None, schema_name: str | None) -> RawOutcome:
        resp = await self._client.responses.create(**self._kwargs(request, json_schema, schema_name))
        refusal = None
        for item in getattr(resp, "output", None) or []:
            for part in getattr(item, "content", None) or []:
                if getattr(part, "type", None) == "refusal":
                    refusal = getattr(part, "refusal", "refused")
        status = getattr(resp, "status", None)
        reason = getattr(getattr(resp, "incomplete_details", None), "reason", None)
        if refusal is not None:
            finish = FinishReason.REFUSAL
        elif status == "completed":
            finish = FinishReason.STOP
        elif status == "incomplete" and reason == "max_output_tokens":
            finish = FinishReason.MAX_TOKENS
        elif status == "incomplete" and reason == "content_filter":
            finish = FinishReason.SAFETY
        else:
            finish = FinishReason.OTHER
        u = getattr(resp, "usage", None)
        usage = TokenUsage()
        if u is not None:
            usage = TokenUsage(
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cached_input_tokens=getattr(getattr(u, "input_tokens_details", None), "cached_tokens", None),
                reasoning_tokens=getattr(getattr(u, "output_tokens_details", None), "reasoning_tokens", None),
            )
        return RawOutcome(
            text=getattr(resp, "output_text", None) or None,
            finish_reason=finish,
            usage=usage,
            actual_model=getattr(resp, "model", None),
            request_id=getattr(resp, "_request_id", None),
            refusal_detail=refusal,
        )

    async def _stream(self, request: LLMRequest) -> AsyncIterator[str]:
        stream = await self._client.responses.create(**self._kwargs(request, None, None), stream=True)
        async for event in stream:
            if getattr(event, "type", None) == "response.output_text.delta":
                yield event.delta

    def _map_error(self, exc: Exception) -> ProviderError:
        status = getattr(exc, "status_code", None)
        msg = f"{type(exc).__name__}: {getattr(exc, 'message', '') or ''}".strip()
        if isinstance(exc, openai.APITimeoutError):
            return ProviderTimeout(msg, provider=self.name)
        if isinstance(exc, openai.APIConnectionError):
            return ProviderUnavailable(msg, provider=self.name)
        if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
            return AuthenticationFailed(msg, provider=self.name, status_code=status)
        if isinstance(exc, openai.NotFoundError):
            return InvalidModel(msg, provider=self.name, status_code=status)
        if isinstance(exc, openai.RateLimitError):
            return RateLimited(msg, provider=self.name, status_code=status)
        if isinstance(exc, openai.APIStatusError):
            if status is not None and status >= 500:
                return ProviderUnavailable(msg, provider=self.name, status_code=status)
            return BadRequest(msg, provider=self.name, status_code=status)
        return ProviderError(msg, provider=self.name)
