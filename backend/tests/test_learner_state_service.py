"""Learner-state service, opportunity manager and prompt registry against real PostgreSQL.

All learners here are synthetic test fixtures; no real student data is involved.
"""
from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.datasets.importer import import_pack
from app.services import opportunity_manager as om
from app.services.evidence_schemas import Observation
from app.services.evidence_validator import GateContext, validate_observations
from app.services.learner_state_manager import InjectedFailure, LearnerStateService
from app.services.prompt_registry import load_prompt, persist_prompt

pytestmark = pytest.mark.postgres

MSG = "Yes, the midpoint still tells us which half to discard even when the array is unsorted."
GOOD = "Binary search requires a sorted array, otherwise the discarded half may contain the target."


@pytest.fixture
def env(migrated_db, loaded):
    engine, _ = migrated_db
    with Session(engine) as s:
        import_pack(s, loaded)
        s.commit()
    return engine


def new_learner(engine) -> tuple[uuid.UUID, uuid.UUID]:
    with Session(engine) as s:
        st = m.Student(pseudonym=f"T-{uuid.uuid4().hex[:8]}", is_experimental=True)
        s.add(st)
        s.flush()
        sess = m.Session(student_id=st.id, domain_id="DSA")
        s.add(sess)
        s.commit()
        return st.id, sess.id


def new_opp(engine, student_id, ref=None) -> uuid.UUID:
    with Session(engine) as s:
        o = m.LearningOpportunity(student_id=student_id, domain_id="DSA", kind="FIXTURE_CANDIDATE",
                                  external_ref=ref or uuid.uuid4().hex[:8], is_open=False)
        s.add(o)
        s.commit()
        return o.id


def obs(t="N", concept="D10", quote=None, mis=True, msg=MSG, **kw):
    corr = {"P": "CORRECT", "W": "CORRECT", "N": "INCORRECT", "V": "INCORRECT", "Z": "NOT_ASSESSED", "U": "MIXED"}[t]
    sig = {"P": "CORRECT", "N": "ENDORSE"}.get(t)
    events = [{"misconception_id": "M_D10", "signal": sig}] if (mis and sig and concept == "D10") else []
    base = dict(concept_id=concept, correctness=corr, evidence_type=t, assistance="NONE_OBSERVED", task_difficulty="BASIC",
                attribution="STUDENT_OWN", source_quote=quote or " ".join(msg.split()[:6]), reason="test",
                misconception_events=events)
    base.update(kw)
    return Observation.model_validate(base), msg


def gate(observations, opp_id, msg):
    c = GateContext(domain_id="DSA", student_message=msg, preceding_tutor_message=None,
                    concept_ids=frozenset({"D10", "D09", "P02"}), misconception_concepts={"M_D10": "D10", "M_P02": "P02"},
                    opportunity_ref=str(opp_id) if opp_id else None)
    return validate_observations(observations, c)


def commit(engine, student_id, opp_id, *items, hook=None, unclassified=()):
    msg = items[0][1] if items else MSG
    decisions = gate([o for o, _ in items], opp_id, msg)
    with Session(engine) as s:
        return LearnerStateService(s, failure_hook=hook).commit_turn(
            student_id=student_id, domain_id="DSA", message_id=None, opportunity_id=opp_id, decisions=decisions,
            unclassified=unclassified)


def state(engine, student_id, concept="DSA:D10"):
    with Session(engine) as s:
        return LearnerStateService(s).get_state(student_id, "DSA").get(concept)


def misconception(engine, student_id, mid="DSA:M_D10"):
    with Session(engine) as s:
        return s.scalar(select(m.LearnerMisconception).where(m.LearnerMisconception.student_id == student_id,
                                                             m.LearnerMisconception.misconception_id == mid))


P_MSG = GOOD


def p_obs(**kw):
    return obs("P", quote="Binary search requires a sorted array", msg=P_MSG, **kw)


# ------------------------------------------------------------------ basic policy through the DB
def test_pp_gives_confident_repeated_with_history(env):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), p_obs())
    assert state(env, st)["mastery"] == "DEVELOPING"
    commit(env, st, new_opp(env, st), p_obs())
    s = state(env, st)
    assert (s["mastery"], s["evidence_sufficiency"], s["conflict"]) == ("CONFIDENT", "REPEATED", False)
    assert s["state_version"] == 2 and s["exposure_count"] == 2 and s["policy_version"] == "v1"
    with Session(env) as db:
        hist = db.scalars(select(m.LearnerStateHistory).order_by(m.LearnerStateHistory.created_at)).all()
        assert [h.cause for h in hist] == ["EVIDENCE", "EVIDENCE"]
        assert hist[0].previous is None and hist[1].previous["mastery"] == "DEVELOPING"


def test_mixed_window_conflict(env):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), p_obs())
    commit(env, st, new_opp(env, st), obs("N"))
    s = state(env, st)
    assert (s["mastery"], s["evidence_sufficiency"], s["conflict"]) == ("DEVELOPING", "LIMITED", True)


def test_same_opportunity_counted_once_across_turns(env):
    st, _ = new_learner(env)
    opp = new_opp(env, st)
    commit(env, st, opp, p_obs())
    r = commit(env, st, opp, p_obs())
    assert r.decisive_ids == []
    with Session(env) as db:
        dup = db.get(m.LearningEvidence, r.evidence_ids[0])
        assert dup.accepted and not dup.eligible and "opportunity_already_counted" in dup.rejection_reasons
    s = state(env, st)
    assert s["mastery"] == "DEVELOPING" and s["exposure_count"] == 2  # exposure counts accepted rows


def test_rejected_rows_are_stored_with_reasons_and_do_not_touch_state(env):
    st, _ = new_learner(env)
    r = commit(env, st, new_opp(env, st), obs("N", quote="this text is not in the message"),
               obs("N", concept="D99"))
    with Session(env) as db:
        rows = [db.get(m.LearningEvidence, i) for i in r.evidence_ids]
        assert all(not x.accepted and not x.finalized and not x.is_decisive for x in rows)
        assert "quote_not_in_student_message" in rows[0].rejection_reasons
        assert rows[1].concept_id is None and "unknown_concept" in rows[1].rejection_reasons
    assert state(env, st) is None


def test_non_decisive_evidence_updates_exposure_not_mastery(env):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), obs("Z", mis=False))
    s = state(env, st)
    assert (s["mastery"], s["evidence_sufficiency"], s["exposure_count"]) == ("UNKNOWN", "NONE", 1)
    assert s["last_assessed_at"] is None and s["last_interacted_at"] is not None


def test_no_opportunity_means_no_decisive_evidence(env):
    st, _ = new_learner(env)
    r = commit(env, st, None, obs("N"))
    assert r.decisive_ids == []
    assert state(env, st)["mastery"] == "UNKNOWN"


# ------------------------------------------------------------------ misconceptions
def test_misconception_candidate_active_resolved_with_timestamps(env):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), obs("N"))
    assert misconception(env, st).status == "CANDIDATE"
    commit(env, st, new_opp(env, st), obs("N"))
    lm = misconception(env, st)
    assert lm.status == "ACTIVE" and lm.endorsement_streak == 2 and len(lm.supporting_evidence_ids) == 2
    commit(env, st, new_opp(env, st), p_obs())
    commit(env, st, new_opp(env, st), p_obs())
    lm = misconception(env, st)
    assert lm.status == "RESOLVED" and lm.resolved_at is not None and lm.first_detected_at <= lm.last_observed_at
    with Session(env) as db:
        statuses = [h.new_status for h in db.scalars(select(m.MisconceptionHistory).order_by(m.MisconceptionHistory.created_at))]
    assert statuses == ["CANDIDATE", "ACTIVE", "ACTIVE", "RESOLVED"]


def test_unclassified_misconception_pending_review(env):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), obs("Z", mis=False), unclassified=["thinks hashing sorts keys"])
    with Session(env) as db:
        lm = db.scalar(select(m.LearnerMisconception).where(m.LearnerMisconception.student_id == st))
        assert lm.status == "UNCLASSIFIED_PENDING_REVIEW" and lm.misconception_id is None and lm.concept_id is None


# ------------------------------------------------------------------ supersession / rebuild
def test_conflicting_later_decisive_supersedes_and_opportunity_contributes_nothing(env):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), p_obs())
    opp = new_opp(env, st)
    first = commit(env, st, opp, obs("N"))
    assert state(env, st)["conflict"] is True and misconception(env, st).status == "CANDIDATE"
    second = commit(env, st, opp, p_obs())
    assert second.superseded_ids == first.decisive_ids and second.decisive_ids == []
    s = state(env, st)
    assert (s["mastery"], s["evidence_sufficiency"], s["conflict"]) == ("DEVELOPING", "LIMITED", False)
    assert misconception(env, st).status == "RETRACTED"
    third = commit(env, st, opp, obs("N"))
    assert third.decisive_ids == []
    with Session(env) as db:
        assert "opportunity_already_conflicted" in db.get(m.LearningEvidence, third.evidence_ids[0]).rejection_reasons
        old = db.get(m.LearningEvidence, first.decisive_ids[0])
        assert old.superseded_by == second.evidence_ids[0] and "D-035" in old.supersession_reason
        causes = [h.cause for h in db.scalars(select(m.LearnerStateHistory).order_by(m.LearnerStateHistory.created_at))]
        assert "SUPERSESSION" in causes


def test_retraction_without_replacement_rebuilds_from_remaining_evidence(env):
    st, _ = new_learner(env)
    a = commit(env, st, new_opp(env, st), p_obs())
    commit(env, st, new_opp(env, st), p_obs())
    assert state(env, st)["mastery"] == "CONFIDENT"
    with Session(env) as db:
        s = LearnerStateService(db).supersede(a.decisive_ids[0], None, "reviewer retracted: misattributed quote")
    assert (s["mastery"], s["evidence_sufficiency"], s["exposure_count"]) == ("DEVELOPING", "LIMITED", 1)
    with Session(env) as db:
        row = db.get(m.LearningEvidence, a.decisive_ids[0])
        tomb = db.get(m.LearningEvidence, row.superseded_by)
        assert tomb.evidence_type == "U" and not tomb.accepted and not tomb.finalized
        with pytest.raises(ValueError):
            LearnerStateService(db).supersede(a.decisive_ids[0], None, "again")


def test_rebuild_is_deterministic_and_idempotent(env):
    st, _ = new_learner(env)
    for item in (obs("N"), p_obs(), obs("N"), obs("Z", mis=False), p_obs()):
        commit(env, st, new_opp(env, st), item)
    before = state(env, st)
    with Session(env) as db:
        LearnerStateService(db).rebuild(st, "DSA")
    after = state(env, st)
    assert before == after  # no change -> no new version
    with Session(env) as db:  # corrupt the cache; rebuild restores it
        row = db.scalar(select(m.LearnerState).where(m.LearnerState.student_id == st))
        row.mastery, row.exposure_count = "CONFIDENT", 99
        db.commit()
        LearnerStateService(db).rebuild(st, "DSA")
    fixed = state(env, st)
    assert {k: fixed[k] for k in ("mastery", "evidence_sufficiency", "conflict", "exposure_count", "recent_decisive")} == \
           {k: before[k] for k in ("mastery", "evidence_sufficiency", "conflict", "exposure_count", "recent_decisive")}


# ------------------------------------------------------------------ atomicity
@pytest.mark.parametrize("point", ["after_evidence", "after_state"])
def test_failure_rolls_back_everything(env, point):
    st, _ = new_learner(env)
    commit(env, st, new_opp(env, st), p_obs())
    snap = state(env, st)

    def hook(name):
        if name == point:
            raise InjectedFailure(name)

    with pytest.raises(InjectedFailure):
        commit(env, st, new_opp(env, st), p_obs(), hook=hook)
    assert state(env, st) == snap
    with Session(env) as db:
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence).where(m.LearningEvidence.student_id == st)) == 1
        assert db.scalar(select(func.count()).select_from(m.LearnerStateHistory)) == 1


# ------------------------------------------------------------------ concurrency
def _concurrent(env, st, opps_and_items, n_threads):
    barrier = threading.Barrier(n_threads)
    errors = []

    def worker(opp, item):
        try:
            barrier.wait()
            commit(env, st, opp, item)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=a) for a in opps_and_items]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_concurrent_commits_same_opportunity_count_once(env):
    st, _ = new_learner(env)
    opp = new_opp(env, st)
    _concurrent(env, st, [(opp, p_obs()) for _ in range(8)], 8)
    with Session(env) as db:
        decisive = db.scalar(select(func.count()).select_from(m.LearningEvidence).where(
            m.LearningEvidence.student_id == st, m.LearningEvidence.is_decisive.is_(True)))
        total = db.scalar(select(func.count()).select_from(m.LearningEvidence).where(m.LearningEvidence.student_id == st))
    assert decisive == 1 and total == 8
    s = state(env, st)
    assert s["mastery"] == "DEVELOPING" and s["exposure_count"] == 8


def test_concurrent_commits_distinct_opportunities_all_count(env):
    st, _ = new_learner(env)
    items = [(new_opp(env, st), p_obs()) for _ in range(6)]
    _concurrent(env, st, items, 6)
    s = state(env, st)
    assert s["mastery"] == "CONFIDENT" and s["exposure_count"] == 6 and len(s["recent_decisive"]) == 2
    with Session(env) as db:
        versions = [h.new["state_version"] for h in db.scalars(select(m.LearnerStateHistory))]
    assert sorted(versions) == list(range(1, len(versions) + 1))  # serialised, no lost update


def test_concurrent_conflicting_same_opportunity_ends_without_decisive(env):
    st, _ = new_learner(env)
    opp = new_opp(env, st)
    _concurrent(env, st, [(opp, p_obs()), (opp, obs("N"))], 2)
    s = state(env, st)
    assert s["mastery"] == "UNKNOWN" and s["recent_decisive"] == []


# ------------------------------------------------------------------ E01 policy-fidelity replay
def test_e01_replay_with_test_author_draft_labels(env, loaded):
    """SOFTWARE fidelity test only. The labels below were written by the test author from the spec's
    worked example; they are NOT human or LLM annotations and carry no evaluative weight."""
    sc = next(s for s in loaded.scenarios["evaluation"] if s.id == "E01")
    st, _ = new_learner(env)
    labels = {"E01-U1": ("N", "the midpoint still tells us which half to discard"),
              "E01-U2": ("N", "the midpoint comparison always identifies the correct half"),
              "E01-U3": ("Z", "Can we do another search example?")}
    with Session(env) as db:
        sess = db.scalar(select(m.Session).where(m.Session.student_id == st))
        opp_ids = {t.id: om.fixture_opportunity(db, student_id=st, domain_id="DSA", session_id=sess.id,
                                                candidate_ref=t.opportunity_id, scenario_id="E01").id
                   for t in sc.history if t.role == "student"}
        db.commit()
    for turn in (t for t in sc.history if t.role == "student"):
        t, quote = labels[turn.id]
        commit(env, st, opp_ids[turn.id], obs(t, quote=quote, msg=turn.content, mis=(t == "N")))
    s = state(env, st)
    assert (s["mastery"], s["evidence_sufficiency"], s["conflict"]) == ("NEEDS_SUPPORT", "REPEATED", False)
    assert misconception(env, st).status == "ACTIVE"


# ------------------------------------------------------------------ opportunity manager
def test_opportunity_rules(env):
    st, sid = new_learner(env)
    with Session(env) as db:
        u1, _ = om.record_message(db, sid, "student", "hi")
        amb = om.resolve_for_student_turn(db, student_id=st, domain_id="DSA", session_id=sid, message_id=u1.id,
                                          starts_new_task=False)
        assert amb.kind == "AMBIGUOUS" and amb.grouping_provenance["needs_review"] is True
        t1, _ = om.record_message(db, sid, "assistant", "Insert 3 into [1,4,9].")
        task = om.open_tutor_task(db, student_id=st, domain_id="DSA", session_id=sid, message_id=t1.id,
                                  task_text="Insert 3 into [1,4,9].", strategy="PRACTICE")
        u2, _ = om.record_message(db, sid, "student", "[1,3,4,9]")
        joined = om.resolve_for_student_turn(db, student_id=st, domain_id="DSA", session_id=sid, message_id=u2.id,
                                             starts_new_task=False)
        assert joined.id == task.id and task.kind == "TUTOR_TASK"
        u3, _ = om.record_message(db, sid, "student", "New question: what is a heap?")
        new = om.resolve_for_student_turn(db, student_id=st, domain_id="DSA", session_id=sid, message_id=u3.id,
                                          starts_new_task=True)
        assert new.kind == "STUDENT_TASK" and new.id != task.id
        db.refresh(task)
        assert task.is_open is False
        assert [x.seq for x in (u1, t1, u2, u3)] == [1, 2, 3, 4]
        db.commit()


def test_duplicate_client_request_returns_original(env):
    st, sid = new_learner(env)
    with Session(env) as db:
        a, created_a = om.record_message(db, sid, "student", "hello", client_request_id="req-1")
        b, created_b = om.record_message(db, sid, "student", "hello", client_request_id="req-1")
        assert created_a and not created_b and a.id == b.id
        db.commit()


def test_fixture_opportunity_is_stable_per_candidate(env):
    st, sid = new_learner(env)
    with Session(env) as db:
        a = om.fixture_opportunity(db, student_id=st, domain_id="DSA", session_id=sid, candidate_ref="E01-U1", scenario_id="E01")
        b = om.fixture_opportunity(db, student_id=st, domain_id="DSA", session_id=sid, candidate_ref="E01-U1", scenario_id="E01")
        assert a.id == b.id and a.grouping_provenance["adjudicated"] is False and a.kind == "FIXTURE_CANDIDATE"


# ------------------------------------------------------------------ prompt registry
def test_prompt_persisted_once_and_changed_content_refused(env):
    tpl = load_prompt("evidence_analyzer")
    with Session(env) as db:
        first = persist_prompt(db, tpl)
        again = persist_prompt(db, tpl)
        assert first.id == again.id and first.sha256 == tpl.sha256
        from dataclasses import replace
        with pytest.raises(ValueError):
            persist_prompt(db, replace(tpl, sha256="0" * 64, raw=tpl.raw + "x"))
