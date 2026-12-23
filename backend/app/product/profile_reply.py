"""Read-only learning-state answers without a model call or an evidence update."""
from app import models as m
from app.services import opportunity_manager as om
from app.services.learner_snapshot import load_snapshot
from .continuity import profile_record, recent_topics, render_progress
from .live_trace import LiveTrace


def reply_to_progress(sf, student_id, session_id, domain_id, text, client_request_id):
    from .live import TurnOutcome
    with sf() as db:
        msg, created = om.record_message(db, session_id, "student", text, client_request_id)
        if not created:
            return TurnOutcome("DUPLICATE", msg.id)
        mid = msg.id
        LiveTrace.start(db, mid, "PROFILE_READ")
        db.commit()
    return _report(sf, student_id, session_id, domain_id, mid)


def retry_progress(sf, student_id, session_id, domain_id, message_id):
    LiveTrace(sf, message_id).mark("retry", "RUNNING", route="PROFILE_READ")
    return _report(sf, student_id, session_id, domain_id, message_id)


def _report(sf, student_id, session_id, domain_id, mid):
    from .live import TurnOutcome
    recorder = LiveTrace(sf, mid)
    try:
        with sf() as db:
            data = recorder.capture(db, student_id, domain_id)
            snapshot = load_snapshot(db, student_id, domain_id)
            reply_text = render_progress(snapshot, profile_record(db.get(m.Student, student_id)),
                                         recent_topics(db, student_id, domain_id))
            recorder.mark("setup", "SKIPPED", db=db, reason="No provider needed for profile report")
            recorder.mark("profile", "DONE", db=db, source="PostgreSQL", snapshot=data)
            recorder.mark("analysis", "SKIPPED", db=db, reason="Direct progress read; no model call.")
            recorder.mark("gate", "SKIPPED", db=db, reason="No evidence update.")
            recorder.mark("state", "SKIPPED", db=db, reason="Read-only request", before=data, after=data)
            recorder.mark("retrieval", "DONE", db=db, route="PROFILE_READ", source="stored learner state")
            recorder.mark("prerequisites", "SKIPPED", db=db, reason="Profile request")
            recorder.mark("strategy", "SKIPPED", db=db, reason="Profile request")
            recorder.mark("context", "DONE", db=db, source="stored learner state")
            recorder.mark("tutor", "SKIPPED", db=db, reason="Deterministic database-backed answer; no paid call.")
            reply, _ = om.record_message(db, session_id, "assistant", reply_text)
            recorder.mark("response", "DONE", db=db, terminal="COMPLETED", reply_message_id=str(reply.id),
                          response=reply_text, mode="database_report")
            db.commit()
            return TurnOutcome("OK", mid, reply_text, reply.id)
    except Exception as exc:
        recorder.mark("response", "FAILED", terminal="FAILED", error_type=type(exc).__name__)
        raise
