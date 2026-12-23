"""Anthropic adapter (official `anthropic` Python SDK, Messages API).

Verified against the installed SDK (2.18.0) and the Claude API skill docs:
- structured output via `output_config={"format": {"type": "json_schema", "schema": ...}}`;
- no sampling parameters (temperature) on current models -> see capabilities.py;
- `stop_reason == "refusal"` must be checked before reading content.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import anthropic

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

_FINISH = {
    "end_turn": FinishReason.STOP,
    "stop_sequence": FinishReason.STOP,
    "max_tokens": FinishReason.MAX_TOKENS,
    "refusal": FinishReason.REFUSAL,
}


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str | None = None, *, client: Any = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key, max_retries=0, timeout=self.timeout_seconds
        )

    def _kwargs(self, req: LLMRequest, json_schema: dict | None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": req.model,
            "max_tokens": req.max_output_tokens,
            "messages": [m.model_dump() for m in req.messages],
        }
        if req.system:
            kwargs["system"] = req.system
        output_config: dict[str, Any] = {}
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        if req.reasoning_effort:
            output_config["effort"] = req.reasoning_effort
        if output_config:
            kwargs["output_config"] = output_config
        return kwargs

    async def _call(self, request: LLMRequest, json_schema: dict | None, schema_name: str | None) -> RawOutcome:
        resp = await self._client.messages.create(**self._kwargs(request, json_schema))
        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")
        u = resp.usage
        cache_read = getattr(u, "cache_read_input_tokens", None) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", None) or 0
        usage = TokenUsage(
            input_tokens=(u.input_tokens or 0) + cache_read + cache_write,
            output_tokens=u.output_tokens,
            cached_input_tokens=cache_read or None,
        )
        refusal = None
        if resp.stop_reason == "refusal" and getattr(resp, "stop_details", None) is not None:
            refusal = f"refusal category={getattr(resp.stop_details, 'category', None)}"
        return RawOutcome(
            text=text or None,
            finish_reason=_FINISH.get(resp.stop_reason, FinishReason.OTHER),
            usage=usage,
            actual_model=getattr(resp, "model", None),
            request_id=getattr(resp, "_request_id", None),
            refusal_detail=refusal,
        )

    async def _stream(self, request: LLMRequest) -> AsyncIterator[str]:
        async with self._client.messages.stream(**self._kwargs(request, None)) as stream:
            async for text in stream.text_stream:
                yield text

    def _map_error(self, exc: Exception) -> ProviderError:
        status = getattr(exc, "status_code", None)
        msg = f"{type(exc).__name__}: {getattr(exc, 'message', '') or ''}".strip()
        if isinstance(exc, anthropic.APITimeoutError):
            return ProviderTimeout(msg, provider=self.name)
        if isinstance(exc, anthropic.APIConnectionError):
            return ProviderUnavailable(msg, provider=self.name)
        if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
            return AuthenticationFailed(msg, provider=self.name, status_code=status)
        if isinstance(exc, anthropic.NotFoundError):
            return InvalidModel(msg, provider=self.name, status_code=status)
        if isinstance(exc, anthropic.RateLimitError):
            return RateLimited(msg, provider=self.name, status_code=status)
        if isinstance(exc, anthropic.APIStatusError):
            if status is not None and status >= 500:
                return ProviderUnavailable(msg, provider=self.name, status_code=status)
            return BadRequest(msg, provider=self.name, status_code=status)
        return ProviderError(msg, provider=self.name)
