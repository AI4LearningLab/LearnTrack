# LLM provider guide

LearnTrack talks to LLMs only through `app/providers/base.py::LLMProvider`. Domain services never import a vendor SDK, and `tests/test_api_and_isolation.py` enforces this.

## Adapters and what was verified (2026-12-09)

| Provider | SDK (installed) | API surface used | Structured output | Verified how |
|---|---|---|---|---|
| Gemini (default) | `google-genai` 3.8.0 | `client.aio.models.generate_content` | `response_mime_type="application/json"` + `response_json_schema` | Installed-SDK introspection. Google docs pages for models and Gemini 3.5 changes. See D-027 for a docs/SDK mismatch. |
| OpenAI | `openai` 3.66.0 | Responses API `client.responses.create` | `text={"format": {"type": "json_schema", "strict": true, ...}}` | developers.openai.com structured-outputs guide (stored copy 2026-12-08) and SDK introspection |
| Anthropic | `anthropic` 2.18.0 | Messages API `client.messages.create` | `output_config={"format": {"type": "json_schema", "schema": ...}}` | Claude API reference docs and SDK introspection |

**Checked example model IDs**. None is a hard-coded default. You set them in `.env`, and experiment configs freeze them.

| Provider | Model ID | Status / note | Price per 1M tokens (in / out) | Source |
|---|---|---|---|---|
| Gemini | `gemini-3.6-flash` | GA. `gemini-3.5-flash` is deprecated and auto-routes here. | $1.50 / $7.50 | ai.google.dev "latest model" page |
| Gemini | `gemini-3.5-flash-lite` | GA | $0.30 / $2.50 | same |
| OpenAI | `gpt-6.2-sol` | "go-to model for everyday work" | $2.00 / $10.00 (cached $0.10) | developers.openai.com pricing (Standard) |
| OpenAI | `gpt-6.2-astra` | most capable | $8.00 / $40.00 (cached $0.40) | same |
| Anthropic | `claude-opus-5-5` | current default Opus | $4.00 / $20.00 (cache read $0.20) | Claude API docs (model table cached 2026-11-03) |
| Anthropic | `claude-sonnet-5-5` | | $2.00 / $10.00 | same |
| Anthropic | `claude-haiku-5-5` | | $0.10 / $0.50 (≤100K-token prompts) | same |

Prices live in `app/providers/pricing.py`. **Re-verify before any paid run.** The Stage 4 estimator shows them to you before asking for confirmation.

## Behaviour common to all adapters

- **Unsupported parameters are handled explicitly** (D-025). `UNSUPPORTED_PARAM_POLICY=error` (the default) refuses the call. `record` drops the parameter and lists it in `LLMResult.dropped_params`. Current Anthropic models accept no `temperature`. Gemini 3.x accepts it but Google discourages it, so a warning is recorded. OpenAI acceptance per model is unverified, so it is passed through with a warning.
- **Retries**: SDK retries are off. LearnTrack retries only rate limits, timeouts, network errors and 5xx, with exponential backoff up to `LLM_MAX_RETRIES`, and reports `retry_count`.
- **Structured output** is constrained at the provider, then re-validated with the application's Pydantic model. Invalid JSON, schema violations, truncation (`MAX_TOKENS`) and refusals raise errors. They are never converted into accepted evidence.
- **Metadata**: provider, requested and actual model, finish reason, input/output/reasoning/cached tokens, duration, request ID, retry count and estimated cost. Unknown values stay `None`.
- **No provider-side memory**: OpenAI uses `store=False`, and all history is supplied by LearnTrack.

## Switching providers

Change `.env` and restart. Nothing else changes.

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=...
OPENAI_MODEL=gpt-6.2-sol
# mixed setup, e.g. Gemini analyzer + OpenAI tutor:
ANALYZER_PROVIDER=gemini
ANALYZER_MODEL=gemini-3.6-flash
GEMINI_API_KEY=...
```

Only the keys of providers actually used are required. A ChatGPT subscription is not an OpenAI API credential.

## Testing

All provider tests use fake SDK clients that return objects shaped like the installed SDKs' responses. They verify LearnTrack's mapping code, **not** the live APIs. Live smoke tests are **not executed**, because they need your keys and cost money. They will be added as opt-in (`LT_LIVE_SMOKE=1`) and run only with your confirmation.
