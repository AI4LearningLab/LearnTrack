"""Read-only, immutable projection of one learner's authoritative state for reasoning and prompts.

The reasoner, strategy selector and composer operate on this snapshot only (pure functions), so
they cannot write learner state and their inputs are easy to audit and test.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m


@dataclass(frozen=True)
class ConceptStateView:
    concept_id: str               # qualified
    mastery: str
    evidence_sufficiency: str
    conflict: bool
    evidence_ids: tuple[str, ...]  # evidence ids in the current decisive window
    state_version: int = 0


@dataclass(frozen=True)
class MisconceptionView:
    misconception_id: str         # qualified
    concept_id: str               # qualified
    status: str                   # CANDIDATE | ACTIVE | RESOLVED
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class LearnerSnapshot:
    domain_id: str
    states: dict[str, ConceptStateView] = field(default_factory=dict)
    misconceptions: tuple[MisconceptionView, ...] = ()

    def state(self, concept_id: str) -> ConceptStateView:
        return self.states.get(concept_id) or ConceptStateView(concept_id, "UNKNOWN", "NONE", False, ())

    def misconceptions_for(self, concept_id: str, statuses=("CANDIDATE", "ACTIVE", "RESOLVED")) -> list[MisconceptionView]:
        return [x for x in self.misconceptions if x.concept_id == concept_id and x.status in statuses]

    def fingerprint(self) -> tuple:
        """Comparable value used by integrity tests (pre-query state must not change)."""
        return (tuple(sorted((k, v.mastery, v.evidence_sufficiency, v.conflict, v.evidence_ids, v.state_version)
                             for k, v in self.states.items())),
                tuple(sorted((x.misconception_id, x.status, x.evidence_ids) for x in self.misconceptions)))


def state_record(snapshot: LearnerSnapshot) -> dict:
    """Comparable per-turn record with LOCAL ids (same shape as the A1/A1b model output)."""
    def loc(q: str) -> str:
        return q.split(":", 1)[1]
    return {
        "concepts": {loc(k): {"mastery": v.mastery, "evidence_sufficiency": v.evidence_sufficiency,
                              "conflict": v.conflict} for k, v in sorted(snapshot.states.items())},
        "misconceptions": {loc(x.misconception_id): x.status for x in sorted(snapshot.misconceptions,
                                                                             key=lambda x: x.misconception_id)},
    }


def load_snapshot(db: Session, student_id: uuid.UUID, domain_id: str) -> LearnerSnapshot:
    states = {}
    for r in db.scalars(select(m.LearnerState).where(m.LearnerState.student_id == student_id,
                                                     m.LearnerState.domain_id == domain_id)):
        states[r.concept_id] = ConceptStateView(r.concept_id, r.mastery, r.evidence_sufficiency, r.conflict,
                                                tuple(e["evidence_id"] for e in r.recent_decisive), r.state_version)
    mis = tuple(
        MisconceptionView(r.misconception_id, r.concept_id, r.status, tuple(r.supporting_evidence_ids))
        for r in db.scalars(select(m.LearnerMisconception).where(
            m.LearnerMisconception.student_id == student_id, m.LearnerMisconception.domain_id == domain_id,
            m.LearnerMisconception.misconception_id.is_not(None),
            m.LearnerMisconception.status.in_(("CANDIDATE", "ACTIVE", "RESOLVED"))))
    )
    return LearnerSnapshot(domain_id, states, mis)
