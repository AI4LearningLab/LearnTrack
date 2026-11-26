"""Provider contract tests. No network: SDK clients are replaced by fakes that return objects
shaped like the installed SDKs' responses. These tests verify our mapping code, not live APIs."""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace as NS

import anthropic
import httpx
import openai
import pytest
from google.genai import errors as genai_errors
from pydantic import BaseModel

from app.core.config import Component, ProviderName, Settings, UnsupportedParamPolicy
from app.providers import factory
from app.providers.anthropic_provider import AnthropicProvider
from app.providers.base import RawOutcome
from app.providers.exceptions import (
    AuthenticationFailed,
    ConfigurationError,
    InvalidModel,
    MalformedResponse,
    ProviderTimeout,
    RateLimited,
    RefusalError,
    TruncatedOutput,
    UnsupportedParameterError,
)
from app.providers.gemini_provider import GeminiProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.pricing import estimate_cost
from app.providers.schema_utils import strict_json_schema
from app.providers.types import FinishReason, LLMRequest, TokenUsage
from tests.support.mock_provider import MockProvider


class Obs(BaseModel):
    concept_id: str
    evidence_type: str


class Analysis(BaseModel):
    intent: str
    observations: list[Obs]


GOOD = json.dumps({"intent": "CONCEPT_EXPLANATION", "observations": [{"concept_id": "D10", "evidence_type": "N"}]})


def req(**kw) -> LLMRequest:
    base = dict(model="m-1", system="sys", messages=[{"role": "user", "content": "hi"}], max_output_tokens=64)
    base.update(kw)
    return LLMRequest(**base)


async def _nosleep(_):
    return None


def run(coro):
    return asyncio.run(coro)


def _httpx_response(code: int) -> httpx.Response:
    return httpx.Response(code, request=httpx.Request("POST", "https://example.invalid"))


# ---------------------------------------------------------------- configuration / factory
def test_component_override_inherits_global_when_empty():
    s = Settings(_env_file=None, llm_provider="gemini", gemini_model="g-1", openai_model="o-1",
                 tutor_provider="openai", analyzer_model="g-analyzer")
    assert s.resolve(Component.TUTOR) == (ProviderName.OPENAI, "o-1")
    assert s.resolve(Component.ANALYZER) == (ProviderName.GEMINI, "g-analyzer")
    assert s.resolve(Component.SUMMARY) == (ProviderName.GEMINI, "g-1")


def test_only_the_used_provider_key_is_required():
    s = Settings(_env_file=None, llm_provider="anthropic", anthropic_model="claude-opus-5-5", anthropic_api_key="k")
    provider, model = factory.provider_for(Component.TUTOR, s)
    assert provider.name == "anthropic" and model == "claude-opus-5-5"


def test_missing_key_and_missing_model_fail_fast():
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY"):
        factory.provider_for(Component.TUTOR, Settings(_env_file=None, llm_provider="openai", openai_model="x"))
    with pytest.raises(ConfigurationError, match="no model configured"):
        factory.provider_for(Component.TUTOR, Settings(_env_file=None, llm_provider="gemini", gemini_api_key="k"))


def test_mock_is_not_a_production_provider_and_cannot_shadow_one():
    with pytest.raises(ConfigurationError, match="unknown provider"):
        factory.build_provider("mock", Settings(_env_file=None))
    with pytest.raises(ValueError):
        factory.register_provider("openai", lambda **kw: MockProvider(**kw))
    factory.register_provider("mock", lambda **kw: MockProvider(**kw))
    try:
        assert factory.build_provider("mock", Settings(_env_file=None)).name == "mock"
    finally:
        factory.unregister_provider("mock")


def test_api_keys_never_appear_in_repr_or_logs(caplog):
    s = Settings(_env_file=None, openai_api_key="sk-secret-123", anthropic_api_key="ak-secret-456")
    caplog.set_level(logging.DEBUG)
    logging.getLogger("t").info("settings=%s", s)
    assert "sk-secret-123" not in repr(s) and "ak-secret-456" not in caplog.text


# ---------------------------------------------------------------- shared base behaviour
def test_retry_on_rate_limit_then_success_counts_retries():
    sleeps = []

    async def sleep(x):
        sleeps.append(x)

    p = MockProvider([RateLimited("429"), RateLimited("429"), RawOutcome("ok", FinishReason.STOP, TokenUsage(input_tokens=3, output_tokens=2))],
                     max_retries=2, retry_base_seconds=0.5, sleep=sleep)
    r = run(p.generate_text(req()))
    assert r.text == "ok" and r.retry_count == 2 and sleeps == [0.5, 1.0]


def test_retries_are_bounded():
    p = MockProvider([RateLimited("429")] * 5, max_retries=2, sleep=_nosleep)
    with pytest.raises(RateLimited):
        run(p.generate_text(req()))
    assert len(p.calls) == 3


def test_permanent_errors_are_not_retried():
    p = MockProvider([AuthenticationFailed("401")], max_retries=5, sleep=_nosleep)
    with pytest.raises(AuthenticationFailed):
        run(p.generate_text(req()))
    assert len(p.calls) == 1


def test_timeout_is_normalised_and_retried():
    class Slow(MockProvider):
        async def _call(self, request, json_schema, schema_name):
            self.calls.append((request, json_schema))
            await asyncio.sleep(1)

    p = Slow(timeout_seconds=0.01, max_retries=1, sleep=_nosleep)
    with pytest.raises(ProviderTimeout):
        run(p.generate_text(req()))
    assert len(p.calls) == 2


def test_structured_output_validated_and_never_coerced():
    p = MockProvider([RawOutcome(GOOD, FinishReason.STOP, TokenUsage(input_tokens=10, output_tokens=5))])
    r = run(p.generate_structured(req(), Analysis))
    assert isinstance(r.parsed, Analysis) and r.parsed.observations[0].evidence_type == "N"
    for bad in ('{"intent": "X"}', "not json", '{"intent": 1, "observations": []}'):
        with pytest.raises(MalformedResponse):
            run(MockProvider([RawOutcome(bad, FinishReason.STOP)]).generate_structured(req(), Analysis))


def test_truncated_and_refused_structured_outputs_raise():
    with pytest.raises(TruncatedOutput):
        run(MockProvider([RawOutcome(GOOD[:20], FinishReason.MAX_TOKENS)]).generate_structured(req(), Analysis))
    with pytest.raises(RefusalError):
        run(MockProvider([RawOutcome(None, FinishReason.REFUSAL)]).generate_structured(req(), Analysis))


def test_empty_model_id_is_rejected():
    with pytest.raises(ConfigurationError):
        run(MockProvider().generate_text(req(model="")))


def test_strict_schema_closes_all_objects():
    sch = strict_json_schema(Analysis)
    assert sch["additionalProperties"] is False and sch["required"] == ["intent", "observations"]
    assert sch["$defs"]["Obs"]["additionalProperties"] is False


def test_streaming_contract():
    async def collect():
        return [c async for c in MockProvider().stream_text(req())]

    assert run(collect()) == ["mo", "ck"]


def test_cost_only_from_configured_prices():
    assert estimate_cost("openai", "gpt-6.2-sol", TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)) == 12.0
    assert estimate_cost("openai", "unpriced-model", TokenUsage(input_tokens=10, output_tokens=10)) is None
    assert estimate_cost("gemini", "gemini-3.6-flash", TokenUsage(input_tokens=None, output_tokens=10)) is None
    # cached tokens without a configured cached price -> unavailable rather than guessed
    assert estimate_cost("gemini", "gemini-3.6-flash", TokenUsage(input_tokens=100, output_tokens=1, cached_input_tokens=50)) is None


# ---------------------------------------------------------------- Anthropic adapter
class FakeAnthropicMessages:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.kwargs = resp, exc, None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.resp


def _anth_resp(text, stop="end_turn", **usage):
    u = dict(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    u.update(usage)
    return NS(content=[NS(type="text", text=text)], stop_reason=stop, stop_details=None,
              usage=NS(**u), model="claude-opus-5-5", _request_id="req_1")


def test_anthropic_structured_request_shape_and_usage():
    msgs = FakeAnthropicMessages(_anth_resp(GOOD, cache_read_input_tokens=40))
    p = AnthropicProvider(client=NS(messages=msgs))
    r = run(p.generate_structured(req(model="claude-opus-5-5"), Analysis))
    k = msgs.kwargs
    assert k["system"] == "sys" and k["max_tokens"] == 64 and "temperature" not in k
    assert k["output_config"]["format"]["type"] == "json_schema"
    assert k["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert r.usage.input_tokens == 140 and r.usage.cached_input_tokens == 40 and r.usage.output_tokens == 20
    assert r.request_id == "req_1" and r.actual_model == "claude-opus-5-5"
    assert r.estimated_cost_usd == pytest.approx((100 * 4 + 40 * 0.2 + 20 * 20) / 1e6)


def test_anthropic_temperature_is_explicitly_handled():
    msgs = FakeAnthropicMessages(_anth_resp("hello"))
    with pytest.raises(UnsupportedParameterError):
        run(AnthropicProvider(client=NS(messages=msgs)).generate_text(req(temperature=0.3)))
    r = run(AnthropicProvider(client=NS(messages=msgs), unsupported_param_policy=UnsupportedParamPolicy.RECORD)
            .generate_text(req(temperature=0.3)))
    assert r.dropped_params == ["temperature"] and "temperature" not in msgs.kwargs


def test_anthropic_refusal_and_truncation():
    with pytest.raises(RefusalError):
        run(AnthropicProvider(client=NS(messages=FakeAnthropicMessages(_anth_resp("", stop="refusal")))).generate_text(req()))
    with pytest.raises(TruncatedOutput):
        run(AnthropicProvider(client=NS(messages=FakeAnthropicMessages(_anth_resp('{"in', stop="max_tokens"))))
            .generate_structured(req(), Analysis))


@pytest.mark.parametrize(
    "exc,expected",
    [
        (anthropic.RateLimitError("rl", response=_httpx_response(429), body=None), RateLimited),
        (anthropic.AuthenticationError("auth", response=_httpx_response(401), body=None), AuthenticationFailed),
        (anthropic.NotFoundError("model", response=_httpx_response(404), body=None), InvalidModel),
        (anthropic.APITimeoutError(request=httpx.Request("POST", "https://x.invalid")), ProviderTimeout),
    ],
)
def test_anthropic_error_mapping(exc, expected):
    p = AnthropicProvider(client=NS(messages=FakeAnthropicMessages(exc=exc)), max_retries=0)
    with pytest.raises(expected):
        run(p.generate_text(req()))


# ---------------------------------------------------------------- OpenAI adapter
class FakeResponses:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.kwargs = resp, exc, None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.resp


def _oai_resp(text, status="completed", reason=None, refusal=None):
    content = [NS(type="refusal", refusal=refusal)] if refusal else [NS(type="output_text", text=text)]
    return NS(output=[NS(type="message", content=content)], output_text=text, status=status,
              incomplete_details=NS(reason=reason) if reason else None, model="gpt-6.2-sol-2026-11-01",
              usage=NS(input_tokens=50, output_tokens=30, input_tokens_details=NS(cached_tokens=10),
                       output_tokens_details=NS(reasoning_tokens=12)),
              _request_id="req_o")


def test_openai_structured_request_shape_and_usage():
    fr = FakeResponses(_oai_resp(GOOD))
    r = run(OpenAIProvider(client=NS(responses=fr)).generate_structured(req(model="gpt-6.2-sol"), Analysis))
    k = fr.kwargs
    assert k["instructions"] == "sys" and k["store"] is False and k["max_output_tokens"] == 64
    fmt = k["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["name"] == "Analysis"
    assert r.usage.model_dump() == {"input_tokens": 50, "output_tokens": 30, "reasoning_tokens": 12, "cached_input_tokens": 10}
    assert r.actual_model == "gpt-6.2-sol-2026-11-01" and r.parsed.intent == "CONCEPT_EXPLANATION"
    assert r.estimated_cost_usd == pytest.approx((40 * 2 + 10 * 0.1 + 30 * 10) / 1e6)


def test_openai_temperature_passed_with_warning_and_refusal_truncation():
    fr = FakeResponses(_oai_resp("hi"))
    r = run(OpenAIProvider(client=NS(responses=fr)).generate_text(req(temperature=0.3)))
    assert fr.kwargs["temperature"] == 0.3 and any("not verified" in w for w in r.warnings)
    with pytest.raises(RefusalError):
        run(OpenAIProvider(client=NS(responses=FakeResponses(_oai_resp("", refusal="no")))).generate_text(req()))
    with pytest.raises(TruncatedOutput):
        run(OpenAIProvider(client=NS(responses=FakeResponses(_oai_resp('{"x', "incomplete", "max_output_tokens"))))
            .generate_structured(req(), Analysis))


def test_openai_error_mapping():
    exc = openai.RateLimitError("rl", response=_httpx_response(429), body=None)
    with pytest.raises(RateLimited):
        run(OpenAIProvider(client=NS(responses=FakeResponses(exc=exc)), max_retries=0).generate_text(req()))


# ---------------------------------------------------------------- Gemini adapter
class FakeGeminiModels:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.kwargs = resp, exc, None

    async def generate_content(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.resp


def _gem_resp(text, finish="STOP"):
    return NS(candidates=[NS(finish_reason=NS(name=finish), content=NS(parts=[NS(text=text, thought=False)]))],
              prompt_feedback=None, model_version="gemini-3.6-flash-001", response_id="resp_g",
              usage_metadata=NS(prompt_token_count=80, candidates_token_count=20, thoughts_token_count=5,
                                cached_content_token_count=None))


def _gem(models):
    return GeminiProvider(client=NS(aio=NS(models=models)))


def test_gemini_structured_request_shape_and_usage():
    fm = FakeGeminiModels(_gem_resp(GOOD))
    r = run(_gem(fm).generate_structured(req(model="gemini-3.6-flash"), Analysis))
    cfg = fm.kwargs["config"]
    assert cfg.response_mime_type == "application/json" and cfg.response_json_schema["additionalProperties"] is False
    assert cfg.system_instruction == "sys" and cfg.max_output_tokens == 64
    assert [c.role for c in fm.kwargs["contents"]] == ["user"]
    assert r.usage.output_tokens == 25 and r.usage.reasoning_tokens == 5 and r.usage.input_tokens == 80
    assert r.estimated_cost_usd == pytest.approx((80 * 1.5 + 25 * 7.5) / 1e6)


def test_gemini_temperature_warns_and_safety_maps_to_refusal():
    fm = FakeGeminiModels(_gem_resp("ok"))
    r = run(_gem(fm).generate_text(req(temperature=0.3, messages=[{"role": "user", "content": "a"},
                                                                    {"role": "assistant", "content": "b"},
                                                                    {"role": "user", "content": "c"}])))
    assert fm.kwargs["config"].temperature == 0.3 and any("discouraged" in w for w in r.warnings)
    assert [c.role for c in fm.kwargs["contents"]] == ["user", "model", "user"]
    with pytest.raises(RefusalError):
        run(_gem(FakeGeminiModels(_gem_resp("", "SAFETY"))).generate_text(req()))


@pytest.mark.parametrize("code,expected", [(429, RateLimited), (401, AuthenticationFailed), (404, InvalidModel)])
def test_gemini_error_mapping(code, expected):
    exc = genai_errors.APIError(code, {"error": {"message": "x", "status": "S"}})
    with pytest.raises(expected):
        run(GeminiProvider(client=NS(aio=NS(models=FakeGeminiModels(exc=exc))), max_retries=0).generate_text(req()))


# ---------------------------------------------------------------- provider switching
def test_same_domain_call_works_unchanged_across_providers():
    """A domain-level function written against LLMProvider runs on every adapter without edits."""

    async def analyze(provider) -> Analysis:
        return (await provider.generate_structured(req(), Analysis)).parsed

    providers = [
        AnthropicProvider(client=NS(messages=FakeAnthropicMessages(_anth_resp(GOOD)))),
        OpenAIProvider(client=NS(responses=FakeResponses(_oai_resp(GOOD)))),
        _gem(FakeGeminiModels(_gem_resp(GOOD))),
    ]
    results = [run(analyze(p)) for p in providers]
    assert all(r == results[0] for r in results)


def test_min_interval_paces_attempts_across_instances():
    """D-070: free-tier per-minute quotas; attempts are spaced, retries included."""
    import asyncio as _a
    from app.providers import base as _b
    from tests.support.mock_provider import MockProvider

    slept: list[float] = []

    async def fake_sleep(s):
        slept.append(s)

    _b._LAST_CALL.pop("mock", None)
    p1 = MockProvider(min_interval_seconds=5.0, sleep=fake_sleep)
    p2 = MockProvider(min_interval_seconds=5.0, sleep=fake_sleep)
    from app.providers.types import LLMRequest
    req = LLMRequest(model="m", messages=[{"role": "user", "content": "x"}], max_output_tokens=5)
    _a.run(p1.generate_text(req))
    _a.run(p2.generate_text(req))
    assert len(slept) == 1 and 4.0 < slept[0] <= 5.0
    _b._LAST_CALL.pop("mock", None)
