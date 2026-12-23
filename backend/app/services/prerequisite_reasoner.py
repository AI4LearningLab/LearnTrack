"""Prerequisite reasoner (PDF D09, product spec section 16). Pure function over graph + snapshot.

Rules implemented (reasoner-v1, DECISION_LOG D-043):
- Prerequisites come from the graph within `max_depth` hops (default 2, frozen by D-011); every
  incoming edge is treated as applicable to the task in v1 and its scope is recorded.
- Each prerequisite is classified from the learner's OWN evidence for that prerequisite:
  NEEDS_SUPPORT -> OBSERVED_WEAKNESS; conflict -> CONFLICTING; DEVELOPING -> PARTIAL;
  CONFIDENT -> DEMONSTRATED; UNKNOWN -> UNKNOWN.
- A target difficulty is never propagated to a prerequisite (no inference from the target).
- UNKNOWN never makes a prerequisite a weakness, so it never forces remediation.
- Nothing derived here is written to authoritative learner state.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.graph.repository import GraphRepository

from .learner_snapshot import LearnerSnapshot

REASONER_VERSION = "reasoner-v1"


@dataclass(frozen=True)
class PrerequisiteFinding:
    concept_id: str
    hops: int
    via: tuple[str, ...]
    scopes: tuple[str, ...]
    mastery: str
    evidence_sufficiency: str
    conflict: bool
    category: str          # OBSERVED_WEAKNESS | CONFLICTING | PARTIAL | DEMONSTRATED | UNKNOWN
    evidence_ids: tuple[str, ...]
    misconception_ids: tuple[str, ...]  # CANDIDATE/ACTIVE misconceptions on this prerequisite


@dataclass(frozen=True)
class PrerequisiteContext:
    target: str
    task_scopes: tuple[str, ...]       # scopes of the direct edges into the target
    findings: tuple[PrerequisiteFinding, ...]
    rationale: str
    version: str = REASONER_VERSION

    @property
    def weaknesses(self) -> tuple[PrerequisiteFinding, ...]:
        return tuple(f for f in self.findings if f.category == "OBSERVED_WEAKNESS")

    @property
    def evidenced(self) -> tuple[PrerequisiteFinding, ...]:
        return tuple(f for f in self.findings if f.category != "UNKNOWN" or f.misconception_ids)


def classify(mastery: str, conflict: bool) -> str:
    if mastery == "NEEDS_SUPPORT":
        return "OBSERVED_WEAKNESS"
    if conflict:
        return "CONFLICTING"
    return {"DEVELOPING": "PARTIAL", "CONFIDENT": "DEMONSTRATED"}.get(mastery, "UNKNOWN")


def reason(graph: GraphRepository, snapshot: LearnerSnapshot, target: str, max_depth: int = 2) -> PrerequisiteContext:
    paths = graph.prerequisite_paths(target, max_depth)
    findings = []
    for p in paths:
        st = snapshot.state(p.prerequisite)
        mis = tuple(x.misconception_id for x in snapshot.misconceptions_for(p.prerequisite, ("CANDIDATE", "ACTIVE")))
        findings.append(PrerequisiteFinding(p.prerequisite, p.hops, p.via, p.scopes, st.mastery, st.evidence_sufficiency,
                                            st.conflict, classify(st.mastery, st.conflict), st.evidence_ids, mis))
    scopes = tuple(sorted({p.scopes[-1] for p in paths if p.hops == 1}))
    weak = [f.concept_id for f in findings if f.category == "OBSERVED_WEAKNESS"]
    unknown = [f.concept_id for f in findings if f.category == "UNKNOWN"]
    if not paths:
        why = f"{target} has no prerequisites within {max_depth} hops."
    elif weak:
        why = f"Observed difficulty on prerequisite(s) {', '.join(weak)} from the learner's own evidence."
    else:
        why = "No prerequisite has observed difficulty."
    if unknown:
        why += f" Unknown (not weak): {', '.join(unknown)}."
    return PrerequisiteContext(target, scopes, tuple(findings), why)
