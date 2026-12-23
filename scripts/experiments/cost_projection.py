"""Offline cost PROJECTION (no LLM calls, no DB). Uses the same estimator as `experiment plan`.

Held-out splits are projected only for budgeting; planning or running them stays locked until the
Stage 5 freeze manifest exists. Prices are the configured values in app/providers/pricing.py and
must be re-verified on the official pages before any paid run.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.datasets.loader import load_pack  # noqa: E402
from app.experiments.config import ExperimentConfig, ModelSpec  # noqa: E402
from app.experiments.cost import estimate  # noqa: E402
from app.graph.memory import InMemoryGraphRepository  # noqa: E402

loaded = load_pack(ROOT / "datasets" / "v1_original")
g = InMemoryGraphRepository()
g.import_domain(loaded.domain_pack, loaded.domain_checksum)


def specs(provider, model):
    return dict(analyzer=ModelSpec(provider=provider, model=model, max_output_tokens=4096, temperature=None),
                tutor=ModelSpec(provider=provider, model=model, max_output_tokens=2048, temperature=None),
                summary=ModelSpec(provider=provider, model=model, max_output_tokens=400, temperature=None),
                direct_update=ModelSpec(provider=provider, model=model, max_output_tokens=2048, temperature=None))


MODELS = [("gemini", "gemini-3.6-flash"), ("openai", "gpt-6.2-sol"), ("anthropic", "claude-opus-5-5")]
if "--cheap" in sys.argv:
    MODELS = [("gemini", "gemini-3.5-flash-lite"), ("gemini", "gemini-3.1-flash-lite"), ("gemini", "gemini-2.5-flash-lite"),
              ("anthropic", "claude-haiku-5-5")]
out = {}
for label, split, n_desc in [("development_all_conditions", "development", "8 dev scenarios"),
                             ("main_evaluation_projection", "evaluation", "30 main scenarios"),
                             ("challenge_projection", "challenge", "6 challenge scenarios")]:
    scen = [{"scenario_id": s.id, "history": [t.model_dump() for t in s.history], "final": s.final.model_dump(),
             "assessment_mode": s.assessment_mode} for s in loaded.scenarios[split]]
    for provider, model in MODELS:
        cfg = ExperimentConfig(name=label, split="development", conditions=["A1", "A1b", "A2", "B1", "B2", "B3", "B4", "B5"],
                               repetitions=3, **specs(provider, model))
        est, _ = estimate(cfg, {"projection": label}, scen, g)
        out[f"{label}/{provider}/{model}"] = {
            "scenarios": n_desc, "repetitions": 3, "expected_usd": est["total_expected_usd"],
            "upper_usd": est["total_upper_usd"], "flags": est["flags"],
            "calls": {k: v["calls"] for k, v in est["components"].items()}}
print(json.dumps(out, indent=1))
