"""Pre-run cost estimate (DECISION_LOG D-053). Makes no network calls.

Input tokens: the actual prompts are composed offline (analyzer, B1, B2, summariser, direct
update) and counted as ceil(chars / 4) x 1.2 safety margin. Where a prompt depends on an earlier
LLM output (B3/B5 state block, B4 summary, A1 prior state), a fixed placeholder length is used and
listed under `assumptions`.
Output tokens: an `expected` figure (assumed typical length) and an `upper` figure
(= max_output_tokens for every call). The upper bound assumes the provider counts any hidden
reasoning inside max_output_tokens; that is documented for OpenAI and Anthropic but NOT verified
for Gemini, so Gemini upper bounds are flagged.
Prices come from app.providers.pricing (official pages, retrieval date shown). An unpriced model
makes the estimate incomplete, and an incomplete estimate cannot be confirmed for a paid run.
"""
from __future__ import annotations

import math

from app.graph.repository import GraphRepository
from app.providers.factory import ProviderName
from app.providers.pricing import PRICES
from app.services.evidence_analyzer import AnalyzerInput, DialogueTurn, catalogue_payload
from app.services.evidence_analyzer import compose as compose_analyzer
from app.services.evidence_pipeline import select_dialogue
from app.services.prompt_registry import load_prompt
from app.services.tutor_context import (ConditionContext, PromptSet, TranscriptTurn, TutorConfig, build_b1, build_b2,
                                        build_b4, compose)

from .config import ExperimentConfig, sha256

SAFETY = 1.2
PLACEHOLDER_STATE_CHARS = 1200
PLACEHOLDER_SUMMARY_CHARS = 1000
PLACEHOLDER_PRIOR_STATE_CHARS = 1500
EXPECTED_OUTPUT = {"analyzer": 600, "tutor": 600, "summary": 250, "direct_update": 500}
FREE_PROVIDERS = {"mock"}


def tokens(chars: int) -> int:
    return math.ceil(chars / 4 * SAFETY)


def is_paid(provider: str) -> bool:
    return provider in {p.value for p in ProviderName} or provider not in FREE_PROVIDERS


def estimate(cfg: ExperimentConfig, frozen: dict, scenarios: list[dict], graph: GraphRepository,
             domain_id: str = "DSA") -> tuple[dict, str]:
    """`scenarios`: [{"scenario_id", "history": [turn dicts], "final": turn dict, "assessment_mode"}]."""
    acc: dict[str, dict] = {}

    def add(component: str, calls: int, input_chars: int):
        spec = getattr(cfg, component)
        a = acc.setdefault(component, {"provider": spec.provider, "model": spec.model, "calls": 0,
                                       "input_tokens": 0, "max_output_tokens": spec.max_output_tokens})
        a["calls"] += calls
        a["input_tokens"] += tokens(input_chars) * calls

    conds = set(cfg.conditions)
    prompts = PromptSet.load() if conds & {"B1", "B2", "B3", "B4", "B5"} else None
    if prompts is not None and cfg.context_version:
        prompts = PromptSet(load_prompt("common_tutor_v2"), prompts.strategies)
    catalogue = catalogue_payload(graph, domain_id) if conds & {"A2", "B3", "B5", "A1", "A1b"} else None
    tcfg = TutorConfig(cfg.tutor.provider, cfg.tutor.model, cfg.tutor.max_output_tokens, cfg.tutor.temperature) \
        if cfg.tutor else None
    for sc in scenarios:
        hist = sc["history"]
        student_idx = [i for i, t in enumerate(hist) if t["role"] == "student"]
        if conds & {"A2", "B3", "B5"}:
            tpl = load_prompt("evidence_analyzer")
            for i in student_idx:
                dlg = select_dialogue([DialogueTurn(t["role"], t["content"]) for t in hist[:i]])
                req, _ = compose_analyzer(AnalyzerInput(domain_id, hist[i]["content"], dlg, None, None, []), catalogue,
                                          tpl, cfg.analyzer.model, cfg.analyzer.max_output_tokens, None)
                add("analyzer", cfg.repetitions, len(req.system) + len(req.messages[0].content))
            if conds & {"B3", "B5"}:
                dlg = select_dialogue([DialogueTurn(t["role"], t["content"]) for t in hist])
                req, _ = compose_analyzer(AnalyzerInput(domain_id, sc["final"]["content"], dlg, None, None, []),
                                          catalogue, tpl, cfg.analyzer.model, cfg.analyzer.max_output_tokens, None)
                add("analyzer", cfg.repetitions, len(req.system) + len(req.messages[0].content))
        transcript = [TranscriptTurn(t["role"], t["content"], t["session"]) for t in hist]
        q, mode = sc["final"]["content"], sc["assessment_mode"]
        if "B4" in conds:
            s_tpl = load_prompt("history_summary")
            from app.services.tutor_context import render_transcript
            add("summary", cfg.repetitions, len(s_tpl.body) + len(render_transcript(transcript)) + 60)
        for c in sorted(conds & {"B1", "B2", "B3", "B4", "B5"}):
            if c == "B1":
                ctx = build_b1()
            elif c == "B2":
                ctx = build_b2(transcript)
            elif c == "B4":
                ctx = build_b4("x" * PLACEHOLDER_SUMMARY_CHARS)
            else:
                ctx = ConditionContext("B2", "LEARNER INFORMATION", "x" * (8000 if cfg.context_version else PLACEHOLDER_STATE_CHARS))
            p = compose(q, mode, ctx, tcfg, prompts)
            extra = 700 if c == "B5" else 0   # strategy text upper bound
            add("tutor", cfg.repetitions, len(p.request.system) + len(p.request.messages[0].content) + extra)
        for c in sorted(conds & {"A1", "A1b"}):
            body = load_prompt("direct_state_update" if c == "A1" else "direct_state_update_rules").body
            import json
            cat_chars = len(json.dumps(catalogue, ensure_ascii=False, indent=1))
            for i in student_idx:
                tutor = next((t["content"] for t in reversed(hist[:i]) if t["role"] == "assistant"), "")
                add("direct_update", cfg.repetitions,
                    len(body) + cat_chars + PLACEHOLDER_PRIOR_STATE_CHARS + len(tutor) + len(hist[i]["content"]) + 200)

    total_exp, total_up, complete, flags = 0.0, 0.0, True, []
    for comp, a in acc.items():
        price = PRICES.get((a["provider"], a["model"]))
        a["output_tokens_expected"] = min(EXPECTED_OUTPUT[comp], a["max_output_tokens"]) * a["calls"]
        a["output_tokens_upper"] = a["max_output_tokens"] * a["calls"]
        a["paid"] = is_paid(a["provider"])
        if not a["paid"]:
            a.update(cost_expected_usd=0.0, cost_upper_usd=0.0, price_source="free test provider")
        elif price is None:
            a.update(cost_expected_usd=None, cost_upper_usd=None, price_source="UNPRICED: no verified price")
            complete = False
        else:
            a["cost_expected_usd"] = round((a["input_tokens"] * price.input_per_mtok +
                                            a["output_tokens_expected"] * price.output_per_mtok) / 1e6, 4)
            a["cost_upper_usd"] = round((a["input_tokens"] * price.input_per_mtok +
                                         a["output_tokens_upper"] * price.output_per_mtok) / 1e6, 4)
            a["price_source"] = f"{price.source} (retrieved {price.retrieved}); in ${price.input_per_mtok}/M, out ${price.output_per_mtok}/M"
            if a["provider"] == "gemini":
                flags.append(f"{comp}: Gemini upper bound assumes thinking tokens are capped by max_output_tokens (unverified)")
        if a.get("cost_expected_usd") is not None:
            total_exp += a["cost_expected_usd"]
            total_up += a["cost_upper_usd"]
    est = {
        "config_sha256": sha256(frozen),
        "scenarios": len(scenarios), "repetitions": cfg.repetitions, "conditions": sorted(conds),
        "components": acc,
        "total_expected_usd": round(total_exp, 4) if complete else None,
        "total_upper_usd": round(total_up, 4) if complete else None,
        "complete": complete,
        "paid": any(a["paid"] for a in acc.values()),
        "assumptions": {"chars_per_token": 4, "safety_margin": SAFETY, "expected_output_tokens": EXPECTED_OUTPUT,
                        "placeholder_chars": {"b3_b5_state": 8000 if cfg.context_version else PLACEHOLDER_STATE_CHARS, "b4_summary": PLACEHOLDER_SUMMARY_CHARS,
                                              "a1_prior_state": PLACEHOLDER_PRIOR_STATE_CHARS},
                        "excluded": "retries (bounded, each retry is billed again); provider-side minimum charges"},
        "flags": flags,
    }
    return est, sha256(est)
