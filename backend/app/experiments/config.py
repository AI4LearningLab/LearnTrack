"""Experiment configuration and freezing (spec section 29; DECISION_LOG D-050).

An ExperimentConfig is what the researcher writes. `freeze()` resolves it against the database and
the repository into a FrozenConfig: the exact scenario list (with content hashes), every prompt id,
version and SHA-256 that conditions will use, component versions, dataset checksum and errata,
pricing snapshot, the seeded human-rated repetition per scenario-condition, and the git commit.
Its SHA-256 identifies the run. A run refuses to start or resume if any prompt file changed since
freezing (drift check).

Held-out splits (evaluation, challenge, long_history) are locked: freezing them requires a signed
freeze manifest that verifies (experiments.freeze_manifest; hard rule 6).
"""
from __future__ import annotations

import hashlib
import json
import random
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.providers.pricing import PRICES
from app.services.mastery_policy import get_policy
from app.services.prerequisite_reasoner import REASONER_VERSION
from app.services.prompt_registry import PromptTemplate, load_prompt
from app.services.strategy_selector import STRATEGIES, STRATEGY_POLICY_VERSION
from app.services.tutor_context import COMPOSER_VERSION

ConditionName = Literal["A1", "A1b", "A2", "A3", "B1", "B2", "B3", "B4", "B5"]
HELDOUT_SPLITS = ("evaluation", "challenge", "long_history")
# The synthetic splits live in the extension dataset (app.datasets.extension.EXT_DATASET_NAME), the others in v1 (D-077).
EXTENSION_SPLITS = ("long_history", "dev_variant")
EXTENSION_DATASET = "learntrack-ext"
REPO = Path(__file__).resolve().parents[3]


class HeldoutLocked(PermissionError):
    pass


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: str
    model: str = Field(min_length=1)
    max_output_tokens: int = Field(gt=0)
    temperature: float | None = None


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    dataset_name: str = "learntrack-v1"
    dataset_version: str = "1.0"
    split: Literal["development", "dev_variant", "long_history", "evaluation", "challenge"]
    scenario_ids: list[str] | None = None
    conditions: list[ConditionName]
    repetitions: int = Field(default=3, ge=1, le=20)
    analyzer: ModelSpec | None = None
    tutor: ModelSpec | None = None
    summary: ModelSpec | None = None
    direct_update: ModelSpec | None = None
    policy_version: str = "v1"
    prerequisite_max_depth: int = 2
    seed: int = 20261209
    heldout_manifest_sha256: str | None = None
    context_version: Literal["composer-evidence-v2"] | None = None
    budget_margin: float = Field(default=1.0, ge=1.0, le=3.0)   # spend cap = upper-bound estimate x margin

    @field_validator("conditions")
    @classmethod
    def _unique(cls, v):
        if len(v) != len(set(v)) or not v:
            raise ValueError("conditions must be a non-empty list without duplicates")
        return v

    @model_validator(mode="after")
    def _split_matches_dataset(self):
        if (self.split in EXTENSION_SPLITS) != (self.dataset_name == EXTENSION_DATASET):
            want = EXTENSION_DATASET if self.split in EXTENSION_SPLITS else "the v1 dataset (learntrack-v1)"
            raise ValueError(f"split '{self.split}' lives in {want}, not in dataset '{self.dataset_name}' (D-077)")
        if self.context_version is not None and self.split in HELDOUT_SPLITS:
            raise ValueError("New context version requires a new reviewed research freeze; use development only")
        return self

    def required_components(self) -> set[str]:
        c = set(self.conditions)
        need = set()
        if c & {"A2", "B3", "B5"}:
            need.add("analyzer")
        if c & {"B1", "B2", "B3", "B4", "B5"}:
            need.add("tutor")
        if "B4" in c:
            need.add("summary")
        if c & {"A1", "A1b"}:
            need.add("direct_update")
        return need


# Held-out verifier (Stage 5): signed freeze manifest. Tests may replace it; None locks held-out runs.
HeldoutVerifier = Callable[["ExperimentConfig", Session], bool]
_heldout_verifier: HeldoutVerifier | None = None


def register_heldout_verifier(fn) -> None:
    global _heldout_verifier
    _heldout_verifier = fn


def _verifier():
    if _heldout_verifier is None:
        from .freeze_manifest import make_heldout_verifier
        return make_heldout_verifier()
    return _heldout_verifier


def prompts_for(cfg: ExperimentConfig) -> list[PromptTemplate]:
    names: list[str] = []
    c = set(cfg.conditions)
    if c & {"A2", "B3", "B5"}:
        names.append("evidence_analyzer")
    if c & {"B1", "B2", "B3", "B4", "B5"}:
        names.append("common_tutor_v2" if cfg.context_version else "common_tutor")
    if "B4" in c:
        names.append("history_summary")
    if "B5" in c:
        names += [f"strategies/{s.lower()}" for s in STRATEGIES]
    if "A1" in c:
        names.append("direct_state_update")
    if "A1b" in c:
        names.append("direct_state_update_rules")
    return [load_prompt(n) for n in names]


def config_payload(cfg: ExperimentConfig) -> dict:
    # Preserve historical configuration hashes when the optional development variant is absent.
    return cfg.model_dump(mode="json", exclude={"context_version"} if cfg.context_version is None else set())


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256(obj) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                             encoding="utf-8", timeout=5)
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True,
                               encoding="utf-8", timeout=5)
        return out.stdout.strip() + ("+dirty" if dirty.stdout.strip() else "") if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def rated_repetition(seed: int, scenario_id: str, condition: str, repetitions: int) -> int:
    """Prespecified, seeded repetition that humans rate (D-017)."""
    return random.Random(f"{seed}:{scenario_id}:{condition}").randint(1, repetitions)


def freeze(db: Session, cfg: ExperimentConfig) -> tuple[dict, str, object]:
    missing = [c for c in sorted(cfg.required_components()) if getattr(cfg, c) is None]
    if missing:
        raise ValueError(f"config lacks model specs for: {', '.join(missing)}")
    if cfg.split in HELDOUT_SPLITS:
        if not cfg.heldout_manifest_sha256:
            raise HeldoutLocked(f"split '{cfg.split}' is held out; it needs a signed freeze manifest")
        try:
            ok = _verifier()(cfg, db)
        except ValueError as exc:   # ManifestError
            raise HeldoutLocked(f"split '{cfg.split}' locked: {exc}") from exc
        if not ok:
            raise HeldoutLocked(f"split '{cfg.split}' locked: manifest verification failed")
    get_policy(cfg.policy_version)
    ds = db.scalar(select(m.DatasetVersion).where(m.DatasetVersion.name == cfg.dataset_name,
                                                  m.DatasetVersion.version == cfg.dataset_version))
    if ds is None:
        raise ValueError(f"dataset {cfg.dataset_name} {cfg.dataset_version} not imported")
    rows = list(db.scalars(select(m.Scenario).where(m.Scenario.dataset_version_id == ds.id, m.Scenario.split == cfg.split)
                           .order_by(m.Scenario.scenario_id)))
    if cfg.scenario_ids is not None:
        wanted = set(cfg.scenario_ids)
        unknown = wanted - {r.scenario_id for r in rows}
        if unknown:
            raise ValueError(f"unknown scenario ids in split {cfg.split}: {sorted(unknown)}")
        rows = [r for r in rows if r.scenario_id in wanted]
    if not rows:
        raise ValueError("no scenarios selected")
    scenarios = [{"scenario_id": r.scenario_id, "scenario_pk": str(r.id),
                  "content_sha256": sha256({"history": r.history, "final": r.final, "mode": r.assessment_mode})}
                 for r in rows]
    prompts = prompts_for(cfg)
    used = {(s.provider, s.model) for s in (cfg.analyzer, cfg.tutor, cfg.summary, cfg.direct_update) if s is not None}
    frozen = {
        "config": config_payload(cfg),
        "dataset": {"id": str(ds.id), "checksum": ds.checksum, "errata_version": ds.errata_version,
                    "is_synthetic": ds.is_synthetic},
        "scenarios": scenarios,
        "prompts": [{"prompt_id": p.prompt_id, "version": p.version, "sha256": p.sha256} for p in prompts],
        "versions": {"policy": cfg.policy_version, "reasoner": REASONER_VERSION, "strategy": STRATEGY_POLICY_VERSION,
                     "composer": cfg.context_version or COMPOSER_VERSION,
                     "pipeline_revision": "rc2"},
        "pricing": {f"{p}/{mo}": (PRICES[(p, mo)].__dict__ if (p, mo) in PRICES else None) for p, mo in sorted(used)},
        "rated_repetition": {f"{s['scenario_id']}/{c}": rated_repetition(cfg.seed, s["scenario_id"], c, cfg.repetitions)
                             for s in scenarios for c in cfg.conditions if c.startswith("B")},
        "git_commit": git_commit(),
    }
    return frozen, sha256(frozen), ds.id



def check_prompt_drift(frozen: dict) -> list[str]:
    """Names of prompts whose current file hash differs from the frozen one."""
    drift = []
    for p in frozen["prompts"]:
        name = p["prompt_id"].replace("strategy_", "strategies/") if p["prompt_id"].startswith("strategy_") else p["prompt_id"]
        if load_prompt(name).sha256 != p["sha256"]:
            drift.append(p["prompt_id"])
    return drift
