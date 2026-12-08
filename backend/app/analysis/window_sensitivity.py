"""Development-only window sensitivity (w = 1, 2, 3) and v1 vs vN comparison from STORED evidence.

No LLM call is made. Each replay learner's accepted, finalized, current evidence (what the A2 replay
committed) is re-applied, in its original order, under several registered policy versions. The
per-turn mastery is compared with a reference: adjudicated human labels, or LLM-assisted pilot labels
(the label is carried into every output, hard rule 3).

Rules (ANALYSIS_PLAN section 5, DECISION_LOG D-021, D-064):
- Only the development and dev_variant splits are accepted. Any other split raises.
- Every output is labelled EXPLORATORY.
- Cells: for each historical student turn in the reference, the union of concepts in the reference
  and in the prediction. A concept missing from either side counts as UNKNOWN, so spurious updates
  and missed updates both cost accuracy.
- Scenario-level mastery accuracy is the unit. Differences vs the baseline use the paired sign-flip
  permutation test and the percentile bootstrap CI from `app.analysis.stats`.
- D-021: keep the baseline unless another version has a positive mean difference AND a CI whose lower
  bound is > 0. If several qualify, the largest mean wins; ties keep the baseline.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.services.mastery_policy import ConceptPolicyState, PolicyInputError, get_policy

from . import stats

ALLOWED_SPLITS = frozenset({"development", "dev_variant"})
EXPLORATORY = "EXPLORATORY: development splits only, not a confirmatory result (D-021)"
PILOT_LABEL = "LLM-assisted pilot labels (not independent human annotations)"
REFERENCE_SOURCES = ("HUMAN_ADJUDICATED", "LLM_ASSISTED_PILOT")


class SplitNotAllowed(ValueError):
    pass


@dataclass
class TurnEvents:
    turn: str
    events: list[dict] = field(default_factory=list)   # local concept_id + policy event fields


@dataclass
class ScenarioEvidence:
    scenario_id: str
    split: str
    turns: list[TurnEvents]


def _check_split(split: str) -> None:
    if split not in ALLOWED_SPLITS:
        raise SplitNotAllowed(f"split '{split}' is not a development split; window sensitivity is dev-only (D-021)")


def states_per_turn(turns: list[TurnEvents], version: str) -> list[dict]:
    """Re-apply stored events under `version`. Returns [{"turn", "concepts": {cid: mastery}}]."""
    policy = get_policy(version)
    per: dict[str, ConceptPolicyState] = {}
    out = []
    for t in turns:
        for e in t.events:
            ps = per.setdefault(e["concept_id"], ConceptPolicyState(policy=policy))
            try:
                ps.apply(e)
            except PolicyInputError:
                pass   # the policy rejects it with no state change, exactly as the live service does
        out.append({"turn": t.turn, "concepts": {c: s.derive()[0] for c, s in sorted(per.items())}})
    return out


def scenario_mastery_accuracy(predicted: list[dict], reference: dict[str, dict[str, str]]) -> tuple[int, int]:
    """(correct, total) over reference turns; reference = {turn: {concept: mastery}}."""
    by_turn = {p["turn"]: p["concepts"] for p in predicted}
    correct = total = 0
    for turn, ref in reference.items():
        pred = by_turn.get(turn, {})
        for c in set(ref) | set(pred):
            total += 1
            correct += ref.get(c, "UNKNOWN") == pred.get(c, "UNKNOWN")
    return correct, total


def compare_versions(scenarios: list[ScenarioEvidence], references: dict[str, dict[str, dict[str, str]]],
                     reference_source: str, versions=("v1-w1", "v1", "v1-w3"), baseline: str = "v1",
                     n_resamples_perm: int = 100_000, n_resamples_boot: int = 10_000) -> dict:
    if reference_source not in REFERENCE_SOURCES:
        raise ValueError(f"reference_source must be one of {REFERENCE_SOURCES}")
    if baseline not in versions:
        raise ValueError("baseline must be one of the compared versions")
    for s in scenarios:
        _check_split(s.split)
    used = [s for s in scenarios if s.scenario_id in references]
    missing = sorted(s.scenario_id for s in scenarios if s.scenario_id not in references)
    acc: dict[str, dict[str, float | None]] = {v: {} for v in versions}
    for s in used:
        for v in versions:
            c, t = scenario_mastery_accuracy(states_per_turn(s.turns, v), references[s.scenario_id])
            acc[v][s.scenario_id] = c / t if t else None
    comparisons = {}
    for v in versions:
        if v == baseline:
            continue
        ids = [i for i in acc[v] if acc[v][i] is not None and acc[baseline].get(i) is not None]
        diffs = [acc[v][i] - acc[baseline][i] for i in ids]
        if not diffs:
            comparisons[v] = {"n": 0, "note": "no scenario with a reference (not computed)"}
            continue
        mean, lo, hi = stats.bootstrap_ci(diffs, n_resamples=n_resamples_boot)
        p = stats.paired_permutation_test(diffs, n_resamples=n_resamples_perm)
        comparisons[v] = {"n": len(diffs), "mean_diff_vs_baseline": mean, "ci95": [lo, hi], "p_two_sided": p}
    qualifying = {v: c["mean_diff_vs_baseline"] for v, c in comparisons.items()
                  if c.get("n") and c["mean_diff_vs_baseline"] > 0 and c["ci95"][0] > 0}
    best = max(qualifying.values()) if qualifying else None
    winners = [v for v, d in qualifying.items() if d == best]
    selected = winners[0] if len(winners) == 1 else baseline
    labels = [EXPLORATORY] + ([PILOT_LABEL] if reference_source == "LLM_ASSISTED_PILOT" else [])
    return {"labels": labels, "reference_source": reference_source, "baseline": baseline,
            "versions": list(versions), "scenarios": sorted(acc[baseline]), "scenarios_without_reference": missing,
            "scenario_mastery_accuracy": acc, "comparisons": comparisons,
            "d021_selected": selected, "d021_rule": "keep baseline unless mean diff > 0 and CI lower bound > 0",
            "seed": stats.SEED}


# ------------------------------------------------------------------ DB loaders
def load_replay_evidence(db: Session, replay_id: uuid.UUID) -> ScenarioEvidence:
    """Per-turn current accepted evidence of one stored replay (no LLM call)."""
    rp = db.get(m.ExperimentReplay, replay_id)
    if rp is None or rp.status != "COMPLETED" or rp.student_id is None:
        raise ValueError("replay missing or not completed")
    sc = db.get(m.Scenario, rp.scenario_pk)
    _check_split(sc.split)
    student_turns = [t["id"] for t in sc.history if t["role"] == "student"]
    # The trace records one analyzer run per student turn, in order; each run carries its message id.
    run_ids = (rp.trace or {}).get("analyzer_run_ids", [])
    if len(run_ids) != len(student_turns):
        raise ValueError(f"replay has {len(run_ids)} analyzer runs, scenario has {len(student_turns)} student turns")
    msg_of = dict(db.execute(select(m.TutorRun.id, m.TutorRun.message_id).where(
        m.TutorRun.id.in_([uuid.UUID(i) for i in run_ids]))).all())
    turn_of = {msg_of[uuid.UUID(i)]: ref for i, ref in zip(run_ids, student_turns)}
    turns = {ref: TurnEvents(ref) for ref in student_turns}
    rows = db.scalars(select(m.LearningEvidence).where(
        m.LearningEvidence.student_id == rp.student_id, m.LearningEvidence.accepted.is_(True),
        m.LearningEvidence.finalized.is_(True), m.LearningEvidence.superseded_by.is_(None),
        m.LearningEvidence.concept_id.is_not(None)).order_by(m.LearningEvidence.seq))
    for r in rows:
        ref = turn_of.get(r.message_id)
        if ref is None:
            continue
        turns[ref].events.append({"concept_id": r.concept_id.split(":", 1)[1], "evidence_type": r.evidence_type,
                                  "eligible": r.eligible, "evidence_id": str(r.id),
                                  "opportunity_id": str(r.opportunity_id) if r.opportunity_id else None,
                                  "misconception_events": r.misconception_events})
    return ScenarioEvidence(sc.scenario_id, sc.split, [turns[t] for t in student_turns])


def load_reference(db: Session, scenario_pk: uuid.UUID, label_source: str) -> dict[str, dict[str, str]]:
    """{turn: {concept: mastery}} from submitted annotations of ONE label source."""
    if label_source not in REFERENCE_SOURCES:
        raise ValueError(f"label_source must be one of {REFERENCE_SOURCES}")
    out: dict[str, dict[str, str]] = {}
    for a in db.scalars(select(m.HumanAnnotation).where(
            m.HumanAnnotation.scenario_pk == scenario_pk, m.HumanAnnotation.label_source == label_source,
            m.HumanAnnotation.status == "SUBMITTED")):
        js = a.payload.get("judged_states") or {}
        out[a.message_ref] = {c: v["mastery"] for c, v in js.items()}
    return out
