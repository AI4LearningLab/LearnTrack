"""Server-managed learning opportunities and message recording (product spec section 12).

Rules (AUDIT section 5, DECISION_LOG D-037):
- A new message or session never creates an independent opportunity by itself.
- A tutor turn that poses a task opens a TUTOR_TASK opportunity (closing any open one in the session).
- A student turn the analyzer marks `starts_new_task` opens a STUDENT_TASK opportunity.
- Otherwise the student turn joins the open opportunity (conservative grouping). If none is open,
  an AMBIGUOUS opportunity is opened and flagged for review.
- Fixture replay uses the dataset's candidate groupings (FIXTURE_CANDIDATE, external_ref), which
  remain subject to adjudication.
- Opportunity identifiers are always generated here; LLM output never supplies them.
Every decision stores its provenance.
"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import models as m


def record_message(db: Session, session_id: uuid.UUID, role: str, content: str,
                   client_request_id: str | None = None) -> tuple[m.Message, bool]:
    """Append a message. A repeated client_request_id returns the original (duplicate-request protection)."""
    db.execute(select(m.Session.id).where(m.Session.id == session_id).with_for_update())
    if client_request_id is not None:
        existing = db.scalar(select(m.Message).where(m.Message.session_id == session_id,
                                                     m.Message.client_request_id == client_request_id))
        if existing is not None:
            return existing, False
    seq = (db.scalar(select(func.max(m.Message.seq)).where(m.Message.session_id == session_id)) or 0) + 1
    msg = m.Message(session_id=session_id, seq=seq, role=role, content=content, client_request_id=client_request_id)
    db.add(msg)
    db.flush()
    return msg, True


def _open(db: Session, session_id: uuid.UUID) -> m.LearningOpportunity | None:
    return db.scalar(select(m.LearningOpportunity).where(m.LearningOpportunity.session_id == session_id,
                                                         m.LearningOpportunity.is_open.is_(True))
                     .order_by(m.LearningOpportunity.created_at.desc()).limit(1))


def _close_open(db: Session, session_id: uuid.UUID) -> None:
    db.execute(update(m.LearningOpportunity).where(m.LearningOpportunity.session_id == session_id,
                                                   m.LearningOpportunity.is_open.is_(True)).values(is_open=False))


def open_tutor_task(db: Session, *, student_id, domain_id, session_id, message_id, task_text: str,
                    strategy: str | None = None) -> m.LearningOpportunity:
    _close_open(db, session_id)
    opp = m.LearningOpportunity(student_id=student_id, domain_id=domain_id, session_id=session_id,
                                opened_by_message_id=message_id, kind="TUTOR_TASK", task_text=task_text,
                                grouping_provenance={"rule": "tutor_posed_task", "strategy": strategy})
    db.add(opp)
    db.flush()
    return opp


def resolve_for_student_turn(db: Session, *, student_id, domain_id, session_id, message_id,
                             starts_new_task: bool, analyzer_run_id: uuid.UUID | None = None) -> m.LearningOpportunity:
    current = _open(db, session_id)
    if starts_new_task:
        _close_open(db, session_id)
        opp = m.LearningOpportunity(student_id=student_id, domain_id=domain_id, session_id=session_id,
                                    opened_by_message_id=message_id, kind="STUDENT_TASK",
                                    grouping_provenance={"rule": "analyzer_starts_new_task",
                                                         "analyzer_run_id": str(analyzer_run_id) if analyzer_run_id else None})
        db.add(opp)
        db.flush()
        return opp
    if current is not None:
        return current
    opp = m.LearningOpportunity(student_id=student_id, domain_id=domain_id, session_id=session_id,
                                opened_by_message_id=message_id, kind="AMBIGUOUS",
                                grouping_provenance={"rule": "no_open_task", "needs_review": True})
    db.add(opp)
    db.flush()
    return opp


def fixture_opportunity(db: Session, *, student_id, domain_id, session_id, candidate_ref: str,
                        scenario_id: str) -> m.LearningOpportunity:
    """One opportunity per dataset candidate id within an (experimental) learner."""
    existing = db.scalar(select(m.LearningOpportunity).where(m.LearningOpportunity.student_id == student_id,
                                                             m.LearningOpportunity.external_ref == candidate_ref))
    if existing is not None:
        return existing
    opp = m.LearningOpportunity(student_id=student_id, domain_id=domain_id, session_id=session_id, kind="FIXTURE_CANDIDATE",
                                external_ref=candidate_ref, is_open=False,
                                grouping_provenance={"rule": "dataset_candidate_grouping", "scenario_id": scenario_id,
                                                     "adjudicated": False})
    db.add(opp)
    db.flush()
    return opp
