"""Builds providers from Settings. Only the key of the provider actually used is required.

The registry holds production adapters only. A mock provider is NOT registered here; tests
inject one via `register_provider` (tests/support/mock_provider.py), so the product can never
fall back to fake responses.
"""
from __future__ import annotations

from collections.abc import Callable

from app.core.config import Component, ProviderName, Settings

from .base import LLMProvider
from .exceptions import ConfigurationError

ProviderBuilder = Callable[..., LLMProvider]


def _anthropic(**kw) -> LLMProvider:
    from .anthropic_provider import AnthropicProvider

    return AnthropicProvider(**kw)


def _openai(**kw) -> LLMProvider:
    from .openai_provider import OpenAIProvider

    return OpenAIProvider(**kw)


def _gemini(**kw) -> LLMProvider:
    from .gemini_provider import GeminiProvider

    return GeminiProvider(**kw)


_REGISTRY: dict[str, ProviderBuilder] = {
    ProviderName.ANTHROPIC.value: _anthropic,
    ProviderName.OPENAI.value: _openai,
    ProviderName.GEMINI.value: _gemini,
}


def register_provider(name: str, builder: ProviderBuilder) -> None:
    """Test hook. Refuses to shadow a production adapter."""
    if name in (p.value for p in ProviderName):
        raise ValueError(f"cannot override production provider {name!r}")
    _REGISTRY[name] = builder


def unregister_provider(name: str) -> None:
    if name not in (p.value for p in ProviderName):
        _REGISTRY.pop(name, None)


def build_provider(name: str, settings: Settings) -> LLMProvider:
    if name not in _REGISTRY:
        raise ConfigurationError(f"unknown provider {name!r}")
    common = dict(
        max_retries=settings.llm_max_retries,
        retry_base_seconds=settings.llm_retry_base_seconds,
        min_interval_seconds=settings.llm_min_interval_seconds,
        timeout_seconds=settings.llm_timeout_seconds,
        unsupported_param_policy=settings.unsupported_param_policy,
    )
    if name in (p.value for p in ProviderName):
        key = settings.api_key_for(ProviderName(name))
        if key is None or not key.get_secret_value():
            raise ConfigurationError(f"{name.upper()}_API_KEY is not set", provider=name)
        return _REGISTRY[name](api_key=key.get_secret_value(), **common)
    return _REGISTRY[name](**common)


def provider_for(component: Component, settings: Settings) -> tuple[LLMProvider, str]:
    """Returns (provider, model) for a component, honouring per-component overrides."""
    provider_name, model = settings.resolve(component)
    if not model:
        raise ConfigurationError(
            f"no model configured for {component.value} (set {component.value.upper()}_MODEL "
            f"or {provider_name.value.upper()}_MODEL)",
            provider=provider_name.value,
        )
    return build_provider(provider_name.value, settings), model
