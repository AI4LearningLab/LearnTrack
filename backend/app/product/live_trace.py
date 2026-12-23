"""Persistent live diagnostics; only own-session API can read them.

Journal stage data is immutable by append (except a retry starts a new attempt); real
LLM records and evidence remain the source of truth. No new LLM calls are made here.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from fastapi.encoders import jsonable_encoder

from app import models as m
from app.services.learner_snapshot import load_snapshot
from .continuity import profile_record, recent_topics, snapshot_view

log = logging.getLogger(__name__)


def event(stage: str, status: str, **details) -> dict:
    return {"stage": stage, "status": status, "at": datetime.now(timezone.utc).isoformat(), "details": details}


class LiveTrace:
    def __init__(self, sf, message_id):
        self.sf = sf
        self.message_id = message_id

    @staticmethod
    def start(db, message_id, route: str):
        row = m.ProductTurnTrace(message_id=message_id, status="RUNNING",
                                 events=[event("request", "DONE", route=route)])
        db.add(row)

    def mark(self, stage: str, status: str = "DONE", *, db=None, terminal=None, **details):
        """Persist stage, optionally atomically with the state/reply transaction."""
        if db is not None:
            self._append(db, stage, status, terminal, details)
            return
        try:
            with self.sf() as txn:
                self._append(txn, stage, status, terminal, details)
                txn.commit()
        except Exception:
            log.exception("RC3 diagnostic write failed (message %s, stage %s)", self.message_id, stage)

    def _append(self, db, stage, status, terminal, details):
        row = db.get(m.ProductTurnTrace, self.message_id)
        if row is None:
            # Retry of an RC2 turn: no invented earlier snapshots.
            row = m.ProductTurnTrace(message_id=self.message_id, status="RUNNING", events=[])
            db.add(row)
        row.events = [*(row.events or []), event(stage, status, **details)]
        if terminal:
            row.status = terminal
        elif stage == "retry":
            row.status = "RUNNING"

    def capture(self, db, student_id, domain_id):
        states = list(db.scalars(select(m.LearnerState).where(
            m.LearnerState.student_id == student_id, m.LearnerState.domain_id == domain_id)
            .order_by(m.LearnerState.concept_id)))
        misconceptions = list(db.scalars(select(m.LearnerMisconception).where(
            m.LearnerMisconception.student_id == student_id, m.LearnerMisconception.domain_id == domain_id)
            .order_by(m.LearnerMisconception.concept_id, m.LearnerMisconception.id)))
        return {"state": snapshot_view(load_snapshot(db, student_id, domain_id)),
                "authoritative_state_rows": jsonable_encoder([row_dict(r) for r in states]),
                "authoritative_misconception_rows": jsonable_encoder([row_dict(r) for r in misconceptions]),
                "profile": profile_record(db.get(m.Student, student_id)),
                "recent_topics": recent_topics(db, student_id, domain_id)}


def row_dict(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


def _run_view(run):
    """Include real inputs and outputs, not API keys or raw provider errors (which can contain secrets)."""
    fields = ("id", "purpose", "provider", "requested_model", "actual_model", "message_id",
              "composed_messages", "generation_params", "output_text", "parsed_output",
              "finish_reason", "input_tokens", "output_tokens", "duration_ms", "retry_count",
              "estimated_cost_usd", "fallback_used", "created_at")
    result = {k: getattr(run, k) for k in fields}
    result["failed"] = bool(run.error)
    if run.error:
        prefix = run.error.split(":", 1)[0]
        result["error_type"] = prefix if prefix.isidentifier() and len(prefix) < 64 else "ProviderError"
    # Provider error strings may include a credential or request header; never expose them here.
    return result


def list_turns(db, student_id, session_id):
    # The API has already verified ownership. Repeat the join for defense in depth.
    rows = db.execute(select(m.Message.id, m.Message.client_request_id, m.Message.seq,
        func.left(m.Message.content, 180), m.Message.created_at, m.ProductTurnTrace.status,
        m.ProductTurnTrace.events[-1]["stage"].as_string())
        .join(m.Session, m.Session.id == m.Message.session_id)
        .outerjoin(m.ProductTurnTrace, m.ProductTurnTrace.message_id == m.Message.id)
        .where(m.Session.student_id == student_id, m.Message.session_id == session_id, m.Message.role == "student")
        .order_by(m.Message.seq.desc()).limit(100))
    return [{"message_id": mid, "client_request_id": request_id, "sequence": seq, "text": body,
             "created_at": created, "status": status or "LEGACY", "stage": stage}
            for mid, request_id, seq, body, created, status, stage in rows]


def inspect_turn(db, student_id, session_id, message):
    # Correlate only exact IDs. For legacy success, the student_message_id lives in the call parameters.
    # Failed legacy tutor calls use the original message ID. Never infer associations by time.
    trace = db.get(m.ProductTurnTrace, message.id)
    calls = list(db.scalars(select(m.TutorRun).where(
        m.TutorRun.student_id == student_id, m.TutorRun.session_id == session_id,
        m.TutorRun.experiment_run_id.is_(None),
        (m.TutorRun.message_id == message.id) |
        (m.TutorRun.generation_params["student_message_id"].as_string() == str(message.id))
    ).order_by(m.TutorRun.created_at)))
    evidence = list(db.scalars(select(m.LearningEvidence).where(
        m.LearningEvidence.student_id == student_id, m.LearningEvidence.message_id == message.id
    ).order_by(m.LearningEvidence.seq)))
    opportunities = {str(e.opportunity_id) for e in evidence if e.opportunity_id}
    ids = [e.id for e in evidence]
    history = list(db.scalars(select(m.LearnerStateHistory).join(m.LearnerState).where(
        m.LearnerState.student_id == student_id, m.LearnerStateHistory.evidence_id.in_(ids))
        .order_by(m.LearnerStateHistory.created_at))) if ids else []
    mis_history = list(db.scalars(select(m.MisconceptionHistory).join(m.LearnerMisconception).where(
        m.LearnerMisconception.student_id == student_id, m.MisconceptionHistory.evidence_id.in_(ids))
        .order_by(m.MisconceptionHistory.created_at))) if ids else []
    return {
        "message": row_dict(message),
        "status": trace.status if trace else "LEGACY",
        "events": trace.events if trace else [],
        "updated_at": trace.updated_at if trace else None,
        "calls": [_run_view(r) for r in calls],
        "evidence": [row_dict(r) for r in evidence],
        "opportunity_ids": sorted(opportunities),
        "state_history": [row_dict(r) for r in history],
        "misconception_history": [row_dict(r) for r in mis_history],
        "note": "Recorded stage snapshots are historical; evidence rows may have been superseded since the turn. Legacy turns contain only existing logs; missing stages are not reconstructed.",
    }
