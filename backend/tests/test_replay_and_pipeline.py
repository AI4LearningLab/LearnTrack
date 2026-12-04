"""DB-backed integrity and fallback tests: B3 pre-query replay, replay isolation, live pipeline fallbacks.

All learners are synthetic test fixtures. All LLM calls go to the test-only mock provider.
Analyzer outputs below are scripted by the test author for SOFTWARE testing; they are not annotations.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import models as m
from app.datasets.importer import import_pack
from app.graph.memory import InMemoryGraphRepository
from app.providers.base import RawOutcome
from app.providers.exceptions import ProviderUnavailable
from app.providers.types import FinishReason, TokenUsage
from app.services.evidence_analyzer import EvidenceAnalyzer
from app.services.learner_snapshot import load_snapshot
from app.services.replay import (HistoryTurn, ReplayIsolationError, analyze_final_query, new_experimental_learner,
                                 replay_history)
from app.services.tutor_context import PromptSet, TutorConfig, build_b3, build_relevant_state, compose
from app.services.tutoring_pipeline import TutoringPipeline
from tests.support.mock_provider import MockProvider

pytestmark = pytest.mark.postgres
CFG = TutorConfig(provider="mock", model="tutor-model", max_output_tokens=800, temperature=None)


def ob(concept, t, quote, mis=None):
    corr = {"P": "CORRECT", "N": "INCORRECT", "Z": "NOT_ASSESSED", "W": "CORRECT"}[t]
    ev = [{"misconception_id": mis, "signal": "ENDORSE" if t == "N" else "CORRECT"}] if mis else []
    return {"concept_id": concept, "correctness": corr, "evidence_type": t, "assistance": "NONE_OBSERVED",
            "task_difficulty": "BASIC", "attribution": "STUDENT_OWN", "source_quote": quote, "reason": "scripted",
            "misconception_events": ev}


def out(observations=(), intent="ANSWERING_TASK", targets=("D10",), new_task=False, unclassified=()):
    return RawOutcome(json.dumps({"intent": intent, "target_concept_ids": list(targets), "starts_new_task": new_task,
                                  "observations": list(observations), "unclassified_misconceptions": list(unclassified)}),
                      FinishReason.STOP, TokenUsage(input_tokens=10, output_tokens=10))


E01_SCRIPT = [
    out([ob("D10", "N", "the midpoint still tells us which half to discard", "M_D10")]),
    out([ob("D10", "N", "the midpoint comparison always identifies the correct half", "M_D10")]),
    out([ob("D10", "Z", "Can we do another search example?")], intent="PRACTICE_REQUEST"),
]


@pytest.fixture
def env(migrated_db, loaded):
    engine, _ = migrated_db
    with Session(engine) as s:
        import_pack(s, loaded)
        s.commit()
    g = InMemoryGraphRepository()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    return engine, g


def history(sc):
    return [HistoryTurn(t.id, t.session, t.role, t.content, t.opportunity_id) for t in sc.history]


def e01(loaded):
    return next(s for s in loaded.scenarios["evaluation"] if s.id == "E01")


def replay_e01(engine, graph, loaded, final_output):
    sc = e01(loaded)
    analyzer = EvidenceAnalyzer(MockProvider(E01_SCRIPT + [final_output]), "analyzer-model", graph)
    with Session(engine) as db:
        st = new_experimental_learner(db, "DSA", "E01")
        db.commit()
        trace = asyncio.run(replay_history(db, graph, analyzer, student_id=st.id, domain_id="DSA",
                                           history=history(sc), scenario_ref="E01"))
        before = load_snapshot(db, st.id, "DSA")
        n_before = db.scalar(select(func.count()).select_from(m.LearningEvidence).where(m.LearningEvidence.student_id == st.id))
        fq = asyncio.run(analyze_final_query(db, graph, analyzer, student_id=st.id, domain_id="DSA",
                                             history=history(sc), final_text=sc.final.content))
        after = load_snapshot(db, st.id, "DSA")
        n_after = db.scalar(select(func.count()).select_from(m.LearningEvidence).where(m.LearningEvidence.student_id == st.id))
        return st.id, trace, before, after, n_before, n_after, fq


# ------------------------------------------------------------------ B3 pre-query state
def test_final_query_does_not_modify_b3_pre_query_state(env, loaded):
    engine, graph = env
    final = out([ob("D10", "P", "my binary search miss targets in some arrays")], intent="DEBUGGING", targets=("D10", "D11"))
    sid, trace, before, after, n_before, n_after, fq = replay_e01(engine, graph, loaded, final)
    assert trace.analyzed_turns == 3 and trace.failed_turns == []
    d10 = before.state("DSA:D10")
    assert (d10.mastery, d10.evidence_sufficiency) == ("NEEDS_SUPPORT", "REPEATED")
    assert [x.status for x in before.misconceptions] == ["ACTIVE"]
    assert before.fingerprint() == after.fingerprint() == fq.snapshot_before.fingerprint()
    assert n_before == n_after == 3
    assert fq.query.target_concept_ids == ("DSA:D10", "DSA:D11") and fq.query.intent == "DEBUGGING"
    assert fq.observations and fq.observations[0]["evidence_type"] == "P"   # kept for separate evaluation only
    with Session(engine) as db:
        run = db.get(m.TutorRun, fq.run_id)
        assert run.composed_messages["committed"] is False
        assert db.scalar(select(func.count()).select_from(m.Message).join(m.Session).where(
            m.Session.student_id == sid, m.Message.content == e01(loaded).final.content)) == 0


def test_b3_context_identical_whatever_the_final_query_says(env, loaded):
    engine, graph = env
    prompts = PromptSet.load()
    texts = []
    for final in (out([ob("D10", "P", "my binary search miss targets in some arrays")], intent="DEBUGGING"),
                  out([ob("D10", "N", "my binary search miss targets in some arrays", "M_D10")], intent="DEBUGGING")):
        _, _, before, after, *_rest, fq = replay_e01(engine, graph, loaded, final)
        rs = build_relevant_state(fq.query, after, graph)
        texts.append(compose("q", "practice", build_b3(rs), CFG, prompts).request.messages[0].content)
    assert texts[0] == texts[1]


def test_replay_refuses_real_student_accounts(env, loaded):
    engine, graph = env
    with Session(engine) as db:
        u = m.User(email=f"{uuid.uuid4().hex[:6]}@example.invalid", password_hash="x", role="STUDENT")
        db.add(u)
        db.flush()
        real = m.Student(pseudonym=f"R-{uuid.uuid4().hex[:6]}", user_id=u.id)
        db.add(real)
        db.commit()
        with pytest.raises(ReplayIsolationError):
            asyncio.run(replay_history(db, graph, EvidenceAnalyzer(MockProvider(), "a", graph), student_id=real.id,
                                       domain_id="DSA", history=history(e01(loaded)), scenario_ref="E01"))
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence)) == 0


def test_replay_analyzer_failure_keeps_state_and_is_recorded(env, loaded):
    engine, graph = env
    script = [E01_SCRIPT[0], RawOutcome("not json", FinishReason.STOP), E01_SCRIPT[2]]
    with Session(engine) as db:
        st = new_experimental_learner(db, "DSA", "E01")
        db.commit()
        trace = asyncio.run(replay_history(db, graph, EvidenceAnalyzer(MockProvider(script), "a", graph),
                                           student_id=st.id, domain_id="DSA", history=history(e01(loaded)),
                                           scenario_ref="E01"))
        assert trace.failed_turns == ["E01-U2"] and trace.analyzed_turns == 2
        s = load_snapshot(db, st.id, "DSA").state("DSA:D10")
        assert (s.mastery, s.evidence_sufficiency) == ("NEEDS_SUPPORT", "LIMITED")
        errs = db.scalars(select(m.TutorRun.error).where(m.TutorRun.student_id == st.id, m.TutorRun.error.is_not(None))).all()
        assert len(errs) == 1 and "MalformedResponse" in errs[0]


def test_replays_of_two_scenarios_are_isolated(env, loaded):
    engine, graph = env
    a, *_ = replay_e01(engine, graph, loaded, out(intent="DEBUGGING"))
    b, *_ = replay_e01(engine, graph, loaded, out(intent="DEBUGGING"))
    with Session(engine) as db:
        for sid in (a, b):
            assert db.scalar(select(func.count()).select_from(m.LearningEvidence).where(m.LearningEvidence.student_id == sid)) == 3


# ------------------------------------------------------------------ live pipeline and fallbacks
def live_learner(engine):
    with Session(engine) as db:
        st = m.Student(pseudonym=f"L-{uuid.uuid4().hex[:8]}", is_experimental=True)
        db.add(st)
        db.flush()
        sess = m.Session(student_id=st.id, domain_id="DSA")
        db.add(sess)
        db.commit()
        return st.id, sess.id


def pipeline(engine, graph, analyzer_script, tutor_script):
    an = EvidenceAnalyzer(MockProvider(analyzer_script, max_retries=0), "analyzer-model", graph)
    return TutoringPipeline(sessionmaker(engine), graph, an, MockProvider(tutor_script, max_retries=0), CFG)


Q1 = "I think binary search works on unsorted arrays because the midpoint picks the half."


def test_live_turn_commits_evidence_then_tutors_with_strategy(env):
    engine, graph = env
    st, sid = live_learner(engine)
    p = pipeline(engine, graph, [out([ob("D10", "N", "binary search works on unsorted arrays", "M_D10")],
                                     intent="CONCEPT_EXPLANATION", new_task=True)],
                 [RawOutcome("Let's check that with an example.", FinishReason.STOP)])
    r = asyncio.run(p.handle(student_id=st, session_id=sid, domain_id="DSA", text=Q1, client_request_id="r1"))
    assert r.status == "OK" and r.fallbacks == [] and len(r.evidence_ids) == 1
    assert r.decision.strategy == "DIAGNOSTIC_QUESTION"   # one N -> CANDIDATE misconception -> clarify
    with Session(engine) as db:
        run = db.get(m.TutorRun, r.tutor_run_id)
        assert run.purpose == "TUTOR" and run.composed_messages["condition"] == "LIVE"
        assert Q1 in run.composed_messages["user"] and "TUTORING STRATEGY" in run.composed_messages["system"]
        assert run.generation_params["strategy"]["strategy"] == "DIAGNOSTIC_QUESTION"
        assert len(run.prompt_version_ids) == 2 and run.fallback_used is False
        opp = db.scalar(select(m.LearningOpportunity).where(m.LearningOpportunity.session_id == sid,
                                                            m.LearningOpportunity.is_open.is_(True)))
        assert opp.kind == "TUTOR_TASK" and opp.task_text == "Let's check that with an example."
        roles = db.scalars(select(m.Message.role).where(m.Message.session_id == sid).order_by(m.Message.seq)).all()
        assert roles == ["student", "assistant"]


def test_analysis_failure_keeps_state_and_gives_general_tutoring(env):
    engine, graph = env
    st, sid = live_learner(engine)
    p = pipeline(engine, graph, [ProviderUnavailable("503", provider="mock", status_code=503)],
                 [RawOutcome("General answer.", FinishReason.STOP)])
    r = asyncio.run(p.handle(student_id=st, session_id=sid, domain_id="DSA", text=Q1))
    assert r.status == "OK" and r.fallbacks == ["analysis_failed"] and r.evidence_ids == []
    assert r.decision.strategy == "GUIDED_PRACTICE"
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence)) == 0
        assert db.scalar(select(func.count()).select_from(m.LearnerState)) == 0
        tut = db.get(m.TutorRun, r.tutor_run_id)
        assert tut.fallback_used and "LEARNER INFORMATION" not in tut.composed_messages["user"]
        an = db.scalar(select(m.TutorRun).where(m.TutorRun.purpose == "ANALYZER"))
        assert an.fallback_used and "ProviderUnavailable" in an.error


def test_tutor_failure_keeps_evidence_and_retry_does_not_reapply(env):
    engine, graph = env
    st, sid = live_learner(engine)
    p = pipeline(engine, graph, [out([ob("D10", "N", "binary search works on unsorted arrays", "M_D10")])],
                 [ProviderUnavailable("503", provider="mock", status_code=503), RawOutcome("Retried answer.", FinishReason.STOP)])
    r = asyncio.run(p.handle(student_id=st, session_id=sid, domain_id="DSA", text=Q1))
    assert r.status == "TUTOR_FAILED" and "tutor_failed" in r.fallbacks and r.reply is None
    with Session(engine) as db:
        n_ev = db.scalar(select(func.count()).select_from(m.LearningEvidence))
        v = db.scalar(select(m.LearnerState.state_version))
        assert n_ev == 1 and "ProviderUnavailable" in db.get(m.TutorRun, r.tutor_run_id).error
    r2 = asyncio.run(p.retry_tutor(student_id=st, session_id=sid, domain_id="DSA", student_message_id=r.student_message_id))
    assert r2.status == "OK" and r2.reply == "Retried answer." and r2.decision.strategy == "DIAGNOSTIC_QUESTION"
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence)) == n_ev
        assert db.scalar(select(m.LearnerState.state_version)) == v
        assert db.scalar(select(func.count()).select_from(m.TutorRun).where(m.TutorRun.purpose == "ANALYZER")) == 1


def test_duplicate_request_is_not_analysed_twice(env):
    engine, graph = env
    st, sid = live_learner(engine)
    p = pipeline(engine, graph, [out([ob("D10", "N", "binary search works on unsorted arrays", "M_D10")])],
                 [RawOutcome("A.", FinishReason.STOP)])
    asyncio.run(p.handle(student_id=st, session_id=sid, domain_id="DSA", text=Q1, client_request_id="same"))
    r = asyncio.run(p.handle(student_id=st, session_id=sid, domain_id="DSA", text=Q1, client_request_id="same"))
    assert r.status == "DUPLICATE"
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence)) == 1
        assert db.scalar(select(func.count()).select_from(m.TutorRun)) == 2


class BrokenPrereqGraph(InMemoryGraphRepository):
    def prerequisite_paths(self, concept_id, max_depth):
        raise ConnectionError("neo4j down")


def test_graph_failure_falls_back_without_prerequisites(env, loaded):
    engine, _ = env
    g = BrokenPrereqGraph()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    st, sid = live_learner(engine)
    p = pipeline(engine, g, [out([ob("D10", "N", "binary search works on unsorted arrays", "M_D10")])],
                 [RawOutcome("A.", FinishReason.STOP)])
    r = asyncio.run(p.handle(student_id=st, session_id=sid, domain_id="DSA", text=Q1))
    assert r.status == "OK" and "graph_unavailable" in r.fallbacks and len(r.evidence_ids) == 1
    with Session(engine) as db:
        assert db.get(m.TutorRun, r.tutor_run_id).fallback_used
