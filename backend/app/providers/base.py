"""Provider abstraction. Domain services depend on `LLMProvider` only, never on a vendor SDK.

Shared behaviour lives here so every adapter gets identical semantics:
- explicit handling of unsupported generation parameters (error or record, never silent);
- bounded retries with exponential backoff, only for retryable errors; SDK-internal retries are
  disabled in adapters so `retry_count` is accurate;
- timing, cost estimation from configured prices only;
- structured output is re-validated with the application's Pydantic model; failures raise
  MalformedResponse and are never coerced.
"""
from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.core.config import UnsupportedParamPolicy

from .capabilities import CAPABILITIES
from .exceptions import (
    ConfigurationError,
    MalformedResponse,
    ProviderError,
    RefusalError,
    TruncatedOutput,
    UnsupportedParameterError,
)
from .pricing import estimate_cost
from .types import FinishReason, LLMRequest, LLMResult, TokenUsage

T = TypeVar("T", bound=BaseModel)
_LAST_CALL: dict[str, float] = {}   # provider name -> monotonic time of the last attempt (D-070)


@dataclass
class RawOutcome:
    """What an adapter extracts from one SDK response."""

    text: str | None
    finish_reason: FinishReason
    usage: TokenUsage = field(default_factory=TokenUsage)
    actual_model: str | None = None
    request_id: str | None = None
    refusal_detail: str | None = None


class LLMProvider(ABC):
    name: str = "abstract"

    def __init__(
        self,
        *,
        max_retries: int = 2,
        retry_base_seconds: float = 1.0,
        timeout_seconds: float = 60.0,
        unsupported_param_policy: UnsupportedParamPolicy = UnsupportedParamPolicy.ERROR,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        min_interval_seconds: float = 0.0,
    ) -> None:
        self.min_interval_seconds = min_interval_seconds
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds
        self.timeout_seconds = timeout_seconds
        self.unsupported_param_policy = unsupported_param_policy
        self._sleep = sleep

    # ---- adapter hooks -------------------------------------------------------------
    @abstractmethod
    async def _call(self, request: LLMRequest, json_schema: dict | None, schema_name: str | None) -> RawOutcome: ...

    @abstractmethod
    def _stream(self, request: LLMRequest) -> AsyncIterator[str]: ...

    @abstractmethod
    def _map_error(self, exc: Exception) -> ProviderError: ...

    # ---- public API ----------------------------------------------------------------
    async def generate_text(self, request: LLMRequest) -> LLMResult:
        req, dropped, warnings = self._prepare(request)
        outcome, retries, elapsed = await self._with_retries(lambda: self._call(req, None, None))
        if outcome.finish_reason in (FinishReason.REFUSAL, FinishReason.SAFETY):
            raise RefusalError(outcome.refusal_detail or "model declined", provider=self.name)
        if outcome.finish_reason == FinishReason.MAX_TOKENS:
            raise TruncatedOutput("text output truncated at max_output_tokens", provider=self.name)
        if not outcome.text or not outcome.text.strip():
            raise MalformedResponse("empty text output", provider=self.name)
        return self._result(req, outcome, retries, elapsed, dropped, warnings)

    async def generate_structured(self, request: LLMRequest, schema: type[T]) -> LLMResult:
        from .schema_utils import strict_json_schema

        req, dropped, warnings = self._prepare(request)
        json_schema = strict_json_schema(schema)
        outcome, retries, elapsed = await self._with_retries(
            lambda: self._call(req, json_schema, schema.__name__)
        )
        if outcome.finish_reason in (FinishReason.REFUSAL, FinishReason.SAFETY):
            raise RefusalError(outcome.refusal_detail or "model declined", provider=self.name)
        if outcome.finish_reason == FinishReason.MAX_TOKENS:
            raise TruncatedOutput("structured output truncated at max_output_tokens", provider=self.name)
        if not outcome.text:
            raise MalformedResponse("empty structured output", provider=self.name)
        try:
            parsed = schema.model_validate_json(outcome.text)
        except ValidationError as exc:
            raise MalformedResponse(f"schema validation failed: {exc.error_count()} error(s)", provider=self.name) from exc
        result = self._result(req, outcome, retries, elapsed, dropped, warnings)
        result.parsed = parsed
        return result

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[str]:
        """Streams text chunks. Not retried mid-stream (partial output would be duplicated)."""
        req, _dropped, _warnings = self._prepare(request)
        try:
            async for chunk in self._stream(req):
                yield chunk
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalise vendor exceptions
            raise self._map_error(exc) from exc

    async def health_check(self, model: str) -> bool:
        await self.generate_text(
            LLMRequest(model=model, messages=[{"role": "user", "content": "Reply with OK."}], max_output_tokens=16)
        )
        return True

    # ---- internals -----------------------------------------------------------------
    def _prepare(self, request: LLMRequest) -> tuple[LLMRequest, list[str], list[str]]:
        if not request.model:
            raise ConfigurationError("model id is empty; set it explicitly", provider=self.name)
        dropped: list[str] = []
        warnings: list[str] = []
        caps = CAPABILITIES[self.name]
        if request.temperature is not None:
            if caps.temperature == "unsupported":
                if self.unsupported_param_policy == UnsupportedParamPolicy.ERROR:
                    raise UnsupportedParameterError(
                        f"{self.name} does not accept temperature; set it to None or use policy=record",
                        provider=self.name,
                    )
                dropped.append("temperature")
                request = request.model_copy(update={"temperature": None})
            elif caps.temperature == "discouraged":
                warnings.append("temperature is accepted but discouraged by the provider for this model family")
            elif caps.temperature == "unverified":
                warnings.append("temperature acceptance for this model was not verified")
        return request, dropped, warnings

    async def _with_retries(self, fn: Callable[[], Awaitable[RawOutcome]]) -> tuple[RawOutcome, int, float]:
        attempt = 0
        start = time.perf_counter()
        paced = 0.0
        while True:
            paced += await self._pace()
            try:
                outcome = await asyncio.wait_for(fn(), timeout=self.timeout_seconds)
                return outcome, attempt, (time.perf_counter() - start - paced) * 1000   # pacing excluded (D-070)
            except ProviderError as exc:
                err = exc
            except asyncio.TimeoutError:
                from .exceptions import ProviderTimeout

                err = ProviderTimeout(f"no response within {self.timeout_seconds}s", provider=self.name)
            except Exception as exc:  # noqa: BLE001
                err = self._map_error(exc)
            if not err.retryable or attempt >= self.max_retries:
                raise err
            await self._sleep(self.retry_base_seconds * (2**attempt))
            attempt += 1

    async def _pace(self) -> float:
        """D-070: spaces call attempts (retries included) by min_interval_seconds, shared by all instances
        of one provider in this process."""
        if self.min_interval_seconds <= 0:
            return 0.0
        wait = _LAST_CALL.get(self.name, float("-inf")) + self.min_interval_seconds - time.monotonic()
        if wait > 0:
            await self._sleep(wait)
        _LAST_CALL[self.name] = time.monotonic()
        return max(wait, 0.0)

    def _result(self, req, outcome: RawOutcome, retries, elapsed, dropped, warnings) -> LLMResult:
        return LLMResult(
            provider=self.name,
            requested_model=req.model,
            actual_model=outcome.actual_model,
            text=outcome.text,
            finish_reason=outcome.finish_reason,
            usage=outcome.usage,
            duration_ms=elapsed,
            request_id=outcome.request_id,
            retry_count=retries,
            estimated_cost_usd=estimate_cost(self.name, req.model, outcome.usage),
            dropped_params=dropped,
            warnings=warnings,
        )
