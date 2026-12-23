"""Learner State Manager: atomic evidence commit, supersession, deterministic rebuild.

Authoritative-state rules (product spec sections 11-13, DECISION_LOG D-035, D-038..D-040):
- Every candidate observation is stored, accepted or rejected, with its reasons (audit trail).
- Only accepted, finalized, non-superseded rows are authoritative. Learner state is ALWAYS the
  deterministic replay (mastery_policy.replay) of those rows for one (student, domain, concept),
  ordered by the global evidence `seq`. There is no incremental update path that could drift.
- One commit (evidence rows + state + misconceptions + history) is one DB transaction.
- Per-learner serialisation: the (student, domain) row in `student_domains` is locked
  FOR UPDATE before any read that decides eligibility. The finalized-evidence check is re-run
  under that lock with fresh data, so two concurrent commits cannot both count one opportunity.
- D-035: a later decisive observation that conflicts with the finalized one in the same
  opportunity supersedes it; the new row is stored non-decisive. The opportunity then contributes
  nothing for that concept (effectively U), and any further decisive observation for that concept
  in that opportunity is ineligible (`opportunity_already_conflicted`).
- Retraction without replacement: a non-authoritative tombstone row (type U, accepted=False,
  finalized=False) is inserted and the retracted row points to it via `superseded_by`.

This module never calls an LLM.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import models as m

from .evidence_validator import GateDecision, check_against_finalized
from .mastery_policy import ConceptPolicyState, get_policy

CONFLICT_REASONS = ("conflicting_decisive_evidence_in_opportunity", "conflicts_with_finalized_evidence_in_opportunity")


class InjectedFailure(RuntimeError):
    """Raised by the failure-injection hook in tests."""


@dataclass
class CommitResult:
    evidence_ids: list[uuid.UUID]
    decisive_ids: list[uuid.UUID]
    superseded_ids: list[uuid.UUID]
    affected_concepts: list[str]
    states: dict[str, dict]
    unclassified_ids: list[uuid.UUID] = field(default_factory=list)


def q(domain_id: str, local_id: str | None) -> str | None:
    return None if local_id is None else f"{domain_id}:{local_id}"


class LearnerStateService:
    def __init__(self, db: Session, policy_version: str = "v1",
                 failure_hook: Callable[[str], None] | None = None):
        self.db = db
        self.policy = get_policy(policy_version)
        self._hook = failure_hook

    def _checkpoint(self, name: str) -> None:
        if self._hook is not None:
            self._hook(name)

    # ------------------------------------------------------------------ locking
    def lock_learner(self, student_id: uuid.UUID, domain_id: str) -> None:
        gv = self.db.scalar(select(m.DomainVersion.graph_version).where(m.DomainVersion.domain_id == domain_id)
                            .order_by(m.DomainVersion.graph_version.desc()).limit(1)) or 1
        self.db.execute(pg_insert(m.StudentDomain).values(student_id=student_id, domain_id=domain_id, graph_version=gv)
                        .on_conflict_do_nothing(index_elements=["student_id", "domain_id"]))
        self.db.execute(select(m.StudentDomain).where(m.StudentDomain.student_id == student_id,
                                                      m.StudentDomain.domain_id == domain_id).with_for_update())

    def _current_rows(self, student_id, domain_id, concept_id: str | None = None, opportunity_id=None):
        stmt = select(m.LearningEvidence).where(
            m.LearningEvidence.student_id == student_id, m.LearningEvidence.domain_id == domain_id,
            m.LearningEvidence.accepted.is_(True), m.LearningEvidence.finalized.is_(True),
            m.LearningEvidence.superseded_by.is_(None))
        if concept_id is not None:
            stmt = stmt.where(m.LearningEvidence.concept_id == concept_id)
        if opportunity_id is not None:
            stmt = stmt.where(m.LearningEvidence.opportunity_id == opportunity_id)
        return list(self.db.scalars(stmt.order_by(m.LearningEvidence.seq)))

    # ------------------------------------------------------------------ commit
    def commit_turn(self, *, student_id: uuid.UUID, domain_id: str, message_id: uuid.UUID | None,
                    opportunity_id: uuid.UUID | None, decisions: list[GateDecision],
                    analyzer_run_id: uuid.UUID | None = None, unclassified: Iterable[str] = (),
                    commit: bool = True) -> CommitResult:
        """Persist one analyzed student turn atomically. On any exception everything is rolled back."""
        try:
            result = self._commit_turn(student_id, domain_id, message_id, opportunity_id, decisions,
                                       analyzer_run_id, list(unclassified))
            if commit:
                self.db.commit()
            return result
        except BaseException:
            self.db.rollback()
            raise

    def _commit_turn(self, student_id, domain_id, message_id, opportunity_id, decisions, analyzer_run_id, unclassified):
        self.lock_learner(student_id, domain_id)

        # Fresh, locked view of this opportunity.
        finalized: dict[str, m.LearningEvidence] = {}
        conflicted: set[str] = set()
        if opportunity_id is not None:
            for row in self.db.scalars(select(m.LearningEvidence).where(
                    m.LearningEvidence.student_id == student_id, m.LearningEvidence.domain_id == domain_id,
                    m.LearningEvidence.opportunity_id == opportunity_id, m.LearningEvidence.finalized.is_(True))):
                local = row.concept_id.split(":", 1)[1] if row.concept_id else None
                if row.is_decisive and row.superseded_by is None:
                    finalized[local] = row
                if row.accepted and any(r in CONFLICT_REASONS for r in row.rejection_reasons):
                    conflicted.add(local)
        check_against_finalized(decisions, {c: r.evidence_type for c, r in finalized.items()})
        for d in decisions:
            if d.is_decisive and d.observation.concept_id in conflicted:
                d.eligible = False
                d.reasons.append("opportunity_already_conflicted")

        known = set(self.db.scalars(select(m.DomainConcept.id).where(m.DomainConcept.domain_id == domain_id)))
        evidence_ids, decisive_ids, superseded_ids = [], [], []
        affected: set[str] = set()
        for d in decisions:
            o = d.observation
            cid = q(domain_id, o.concept_id)
            row = m.LearningEvidence(
                student_id=student_id, domain_id=domain_id, concept_id=cid if cid in known else None,
                opportunity_id=opportunity_id, message_id=message_id, analyzer_run_id=analyzer_run_id,
                evidence_type=o.evidence_type.value, correctness=o.correctness.value, assistance=o.assistance.value,
                task_difficulty=o.task_difficulty.value, source_quote=o.source_quote, reason=o.reason,
                misconception_events=[{"misconception_id": q(domain_id, e.misconception_id), "signal": e.signal.value}
                                      for e in o.misconception_events],
                eligible=d.eligible and d.accepted, accepted=d.accepted, rejection_reasons=list(d.reasons),
                is_decisive=d.is_decisive and opportunity_id is not None, finalized=d.accepted)
            self.db.add(row)
            self.db.flush()
            evidence_ids.append(row.id)
            if row.is_decisive:
                decisive_ids.append(row.id)
            if row.accepted and row.concept_id:
                affected.add(row.concept_id)
            if d.conflicts_with_existing and o.concept_id in finalized:
                old = finalized.pop(o.concept_id)
                old.superseded_by = row.id
                old.supersession_reason = "conflicting_decisive_evidence_in_same_opportunity (D-035)"
                superseded_ids.append(old.id)
                affected.add(old.concept_id)
                self.db.flush()
        self._checkpoint("after_evidence")

        unclassified_ids = []
        for desc in unclassified:
            lm = m.LearnerMisconception(student_id=student_id, domain_id=domain_id, concept_id=None, misconception_id=None,
                                        unclassified_description=desc, status="UNCLASSIFIED_PENDING_REVIEW",
                                        supporting_evidence_ids=[str(i) for i in evidence_ids])
            self.db.add(lm)
            self.db.flush()
            self.db.add(m.MisconceptionHistory(learner_misconception_id=lm.id, evidence_id=None, previous_status=None,
                                               new_status=lm.status, endorsement_streak=0, correction_streak=0))
            unclassified_ids.append(lm.id)

        cause = "SUPERSESSION" if superseded_ids else "EVIDENCE"
        trigger = decisive_ids[-1] if decisive_ids else (evidence_ids[-1] if evidence_ids else None)
        states = {c: self._rebuild_concept(student_id, domain_id, c, cause, trigger) for c in sorted(affected)}
        self._checkpoint("after_state")
        self.db.flush()
        return CommitResult(evidence_ids, decisive_ids, superseded_ids, sorted(affected), states, unclassified_ids)

    # ------------------------------------------------------------------ supersession / rebuild
    def supersede(self, evidence_id: uuid.UUID, replacement_id: uuid.UUID | None, reason: str,
                  commit: bool = True) -> dict:
        """Mark one evidence row superseded (by a replacement row, or retracted via tombstone) and rebuild."""
        try:
            row = self.db.get(m.LearningEvidence, evidence_id)
            if row is None:
                raise KeyError(evidence_id)
            self.lock_learner(row.student_id, row.domain_id)
            self.db.refresh(row)
            if row.superseded_by is not None:
                raise ValueError("evidence already superseded")
            if replacement_id is None:
                tomb = m.LearningEvidence(
                    student_id=row.student_id, domain_id=row.domain_id, concept_id=row.concept_id,
                    opportunity_id=row.opportunity_id, evidence_type="U", correctness="NOT_ASSESSED",
                    assistance="UNKNOWN", task_difficulty="UNKNOWN", source_quote=None,
                    reason=f"retraction tombstone: {reason}", eligible=False, accepted=False,
                    rejection_reasons=["retraction_tombstone"], is_decisive=False, finalized=False)
                self.db.add(tomb)
                self.db.flush()
                replacement_id = tomb.id
            row.superseded_by = replacement_id
            row.supersession_reason = reason
            self.db.flush()
            state = self._rebuild_concept(row.student_id, row.domain_id, row.concept_id, "SUPERSESSION", row.id) \
                if row.concept_id else {}
            if commit:
                self.db.commit()
            return state
        except BaseException:
            self.db.rollback()
            raise

    def rebuild(self, student_id: uuid.UUID, domain_id: str, concept_id: str | None = None,
                commit: bool = True) -> dict[str, dict]:
        """Recompute state from authoritative evidence (all concepts with any evidence or state)."""
        try:
            self.lock_learner(student_id, domain_id)
            if concept_id is not None:
                concepts = {concept_id}
            else:
                concepts = set(self.db.scalars(select(m.LearningEvidence.concept_id).where(
                    m.LearningEvidence.student_id == student_id, m.LearningEvidence.domain_id == domain_id,
                    m.LearningEvidence.concept_id.is_not(None)).distinct()))
                concepts |= set(self.db.scalars(select(m.LearnerState.concept_id).where(
                    m.LearnerState.student_id == student_id, m.LearnerState.domain_id == domain_id)))
            out = {c: self._rebuild_concept(student_id, domain_id, c, "REBUILD", None) for c in sorted(concepts)}
            if commit:
                self.db.commit()
            return out
        except BaseException:
            self.db.rollback()
            raise

    def get_state(self, student_id: uuid.UUID, domain_id: str) -> dict[str, dict]:
        rows = self.db.scalars(select(m.LearnerState).where(m.LearnerState.student_id == student_id,
                                                            m.LearnerState.domain_id == domain_id))
        return {r.concept_id: _state_dict(r) for r in rows}

    # ------------------------------------------------------------------ core replay
    def _rebuild_concept(self, student_id, domain_id, concept_id: str, cause: str, evidence_id) -> dict:
        rows = self._current_rows(student_id, domain_id, concept_id)
        ps = ConceptPolicyState(policy=self.policy)
        mis_meta: dict[str, dict] = {}
        last_assessed: datetime | None = None
        for r in rows:
            counted = ps.apply({"evidence_type": r.evidence_type, "eligible": r.eligible,
                                "opportunity_id": str(r.opportunity_id) if r.opportunity_id else None,
                                "evidence_id": str(r.id), "misconception_events": r.misconception_events})
            if counted:
                last_assessed = r.created_at
                for mid, before, after in ps.last_transitions:
                    meta = mis_meta.setdefault(mid, {"first": r.created_at, "evidence": [], "resolved_at": None})
                    meta["evidence"].append(str(r.id))
                    meta["last"] = r.created_at
                    if after == "RESOLVED" and before != "RESOLVED":
                        meta["resolved_at"] = r.created_at
                    elif after != "RESOLVED":
                        meta["resolved_at"] = None
        mastery, sufficiency, conflict = ps.derive()
        new = {"mastery": mastery, "evidence_sufficiency": sufficiency, "conflict": conflict,
               "recent_decisive": ps.recent_decisive, "exposure_count": len(rows),
               "last_assessed_at": last_assessed.isoformat() if last_assessed else None,
               "last_interacted_at": rows[-1].created_at.isoformat() if rows else None,
               "policy_version": self.policy.version}

        state = self.db.scalar(select(m.LearnerState).where(
            m.LearnerState.student_id == student_id, m.LearnerState.domain_id == domain_id,
            m.LearnerState.concept_id == concept_id))
        if state is None and not rows:
            self._sync_misconceptions(student_id, domain_id, concept_id, ps, mis_meta, evidence_id)
            return {**new, "state_version": 0}
        previous = _state_dict(state) if state is not None else None
        if state is None:
            state = m.LearnerState(student_id=student_id, domain_id=domain_id, concept_id=concept_id, state_version=0)
            self.db.add(state)
        comparable_prev = {k: previous[k] for k in new} if previous else None
        if comparable_prev != new:
            state.mastery, state.evidence_sufficiency, state.conflict = mastery, sufficiency, conflict
            state.recent_decisive = ps.recent_decisive
            state.exposure_count = len(rows)
            state.last_assessed_at = last_assessed
            state.last_interacted_at = rows[-1].created_at if rows else None
            state.policy_version = self.policy.version
            state.state_version = (state.state_version or 0) + 1
            self.db.flush()
            self.db.add(m.LearnerStateHistory(learner_state_id=state.id, evidence_id=evidence_id, cause=cause,
                                              previous=previous, new={**new, "state_version": state.state_version}))
        self._sync_misconceptions(student_id, domain_id, concept_id, ps, mis_meta, evidence_id)
        self.db.flush()
        return _state_dict(state)

    def _sync_misconceptions(self, student_id, domain_id, concept_id, ps: ConceptPolicyState, meta, evidence_id):
        existing = {r.misconception_id: r for r in self.db.scalars(select(m.LearnerMisconception).where(
            m.LearnerMisconception.student_id == student_id, m.LearnerMisconception.domain_id == domain_id,
            m.LearnerMisconception.concept_id == concept_id, m.LearnerMisconception.misconception_id.is_not(None)))}
        for mid, st in ps.misconceptions.items():
            row = existing.pop(mid, None)
            info = meta.get(mid, {})
            target = dict(status=st["status"], endorsement_streak=st["endorsement_streak"],
                          correction_streak=st["correction_streak"], first_detected_at=info.get("first"),
                          last_observed_at=info.get("last"), resolved_at=info.get("resolved_at"),
                          supporting_evidence_ids=info.get("evidence", []))
            if row is None:
                row = m.LearnerMisconception(student_id=student_id, domain_id=domain_id, concept_id=concept_id,
                                             misconception_id=mid, **target)
                self.db.add(row)
                self.db.flush()
                self._mis_history(row, None, evidence_id)
                continue
            before = (row.status, row.endorsement_streak, row.correction_streak)
            for k, v in target.items():
                setattr(row, k, v)
            if before != (row.status, row.endorsement_streak, row.correction_streak):
                self._mis_history(row, before[0], evidence_id)
        for row in existing.values():  # no longer supported by any authoritative event
            if row.status != "RETRACTED":
                prev = row.status
                row.status, row.endorsement_streak, row.correction_streak = "RETRACTED", 0, 0
                row.supporting_evidence_ids = []
                self._mis_history(row, prev, evidence_id)

    def _mis_history(self, row: m.LearnerMisconception, previous_status, evidence_id):
        self.db.flush()
        self.db.add(m.MisconceptionHistory(learner_misconception_id=row.id, evidence_id=evidence_id,
                                           previous_status=previous_status, new_status=row.status,
                                           endorsement_streak=row.endorsement_streak,
                                           correction_streak=row.correction_streak))


def _state_dict(r: m.LearnerState) -> dict:
    return {"mastery": r.mastery, "evidence_sufficiency": r.evidence_sufficiency, "conflict": r.conflict,
            "recent_decisive": r.recent_decisive, "exposure_count": r.exposure_count,
            "last_assessed_at": r.last_assessed_at.isoformat() if r.last_assessed_at else None,
            "last_interacted_at": r.last_interacted_at.isoformat() if r.last_interacted_at else None,
            "policy_version": r.policy_version, "state_version": r.state_version}
