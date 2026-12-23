"""Gemini adapter (official Google Gen AI SDK, `google-genai`).

Verified by introspecting the installed SDK (3.8.0): `GenerateContentConfig` exposes
`response_mime_type` + `response_json_schema`, `system_instruction`, `max_output_tokens`,
`temperature`, `thinking_config(thinking_level=...)`. Note: Google's structured-output web page
(stored copy, retrieval date unknown) shows a nested `response_format` key that this SDK version
does not have; we follow the installed SDK and log the discrepancy (DECISION_LOG D-027).
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as gt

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

_SAFETY = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str | None = None, *, client: Any = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=gt.HttpOptions(
                timeout=int(self.timeout_seconds * 1000),
                retry_options=gt.HttpRetryOptions(attempts=1),  # retries handled in base.py
            ),
        )

    def _args(self, req: LLMRequest, json_schema: dict | None) -> dict[str, Any]:
        contents = [
            gt.Content(role="user" if m.role == "user" else "model", parts=[gt.Part(text=m.content)])
            for m in req.messages
        ]
        cfg: dict[str, Any] = {"max_output_tokens": req.max_output_tokens}
        if req.system:
            cfg["system_instruction"] = req.system
        if req.temperature is not None:
            cfg["temperature"] = req.temperature
        if req.reasoning_effort:
            cfg["thinking_config"] = gt.ThinkingConfig(thinking_level=req.reasoning_effort)
        if json_schema is not None:
            cfg["response_mime_type"] = "application/json"
            cfg["response_json_schema"] = json_schema
        return {"model": req.model, "contents": contents, "config": gt.GenerateContentConfig(**cfg)}

    async def _call(self, request: LLMRequest, json_schema: dict | None, schema_name: str | None) -> RawOutcome:
        resp = await self._client.aio.models.generate_content(**self._args(request, json_schema))
        candidates = getattr(resp, "candidates", None) or []
        finish = FinishReason.UNKNOWN
        refusal = None
        text = None
        if not candidates:
            block = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
            if block is not None:
                finish, refusal = FinishReason.SAFETY, f"prompt blocked: {block}"
        else:
            fr = getattr(candidates[0], "finish_reason", None)
            fr_name = getattr(fr, "name", fr)
            if fr_name == "STOP":
                finish = FinishReason.STOP
            elif fr_name == "MAX_TOKENS":
                finish = FinishReason.MAX_TOKENS
            elif fr_name in _SAFETY:
                finish, refusal = FinishReason.SAFETY, f"finish_reason={fr_name}"
            else:
                finish = FinishReason.OTHER
            parts = getattr(getattr(candidates[0], "content", None), "parts", None) or []
            text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)) or None
        um = getattr(resp, "usage_metadata", None)
        usage = TokenUsage()
        if um is not None:
            out = getattr(um, "candidates_token_count", None)
            thoughts = getattr(um, "thoughts_token_count", None)
            usage = TokenUsage(
                input_tokens=getattr(um, "prompt_token_count", None),
                # billed output includes thinking tokens; keep both for transparency
                output_tokens=None if out is None else out + (thoughts or 0),
                reasoning_tokens=thoughts,
                cached_input_tokens=getattr(um, "cached_content_token_count", None),
            )
        return RawOutcome(
            text=text,
            finish_reason=finish,
            usage=usage,
            actual_model=getattr(resp, "model_version", None),
            request_id=getattr(resp, "response_id", None),
            refusal_detail=refusal,
        )

    async def _stream(self, request: LLMRequest) -> AsyncIterator[str]:
        stream = await self._client.aio.models.generate_content_stream(**self._args(request, None))
        async for chunk in stream:
            if getattr(chunk, "text", None):
                yield chunk.text

    def _map_error(self, exc: Exception) -> ProviderError:
        if isinstance(exc, httpx.TimeoutException):
            return ProviderTimeout(str(exc), provider=self.name)
        if isinstance(exc, httpx.TransportError):
            return ProviderUnavailable(str(exc), provider=self.name)
        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            msg = f"{type(exc).__name__} {code}: {getattr(exc, 'message', '')}"
            if code in (401, 403):
                return AuthenticationFailed(msg, provider=self.name, status_code=code)
            if code == 404:
                return InvalidModel(msg, provider=self.name, status_code=code)
            if code == 429:
                return RateLimited(msg, provider=self.name, status_code=code)
            if code is not None and code >= 500:
                return ProviderUnavailable(msg, provider=self.name, status_code=code)
            return BadRequest(msg, provider=self.name, status_code=code)
        return ProviderError(f"{type(exc).__name__}: {exc}", provider=self.name)
