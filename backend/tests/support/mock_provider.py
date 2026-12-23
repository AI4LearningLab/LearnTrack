"""TEST-ONLY mock provider. Lives under tests/ so the application package cannot import it,
and it is registered only via factory.register_provider inside tests."""
from __future__ import annotations

from collections.abc import AsyncIterator

from app.providers.base import LLMProvider, RawOutcome
from app.providers.capabilities import CAPABILITIES, Capabilities
from app.providers.exceptions import ProviderError
from app.providers.types import FinishReason, LLMRequest, TokenUsage

CAPABILITIES.setdefault("mock", Capabilities(temperature="supported"))


class MockProvider(LLMProvider):
    name = "mock"

    def __init__(self, script: list | None = None, **kwargs):
        super().__init__(**kwargs)
        self.script = list(script or [])
        self.calls: list[tuple[LLMRequest, dict | None]] = []

    async def _call(self, request, json_schema, schema_name) -> RawOutcome:
        self.calls.append((request, json_schema))
        item = self.script.pop(0) if self.script else RawOutcome("mock", FinishReason.STOP, TokenUsage(input_tokens=1, output_tokens=1))
        if isinstance(item, Exception):
            raise item
        return item

    async def _stream(self, request: LLMRequest) -> AsyncIterator[str]:
        for chunk in ("mo", "ck"):
            yield chunk

    def _map_error(self, exc: Exception) -> ProviderError:
        return ProviderError(str(exc), provider=self.name)
