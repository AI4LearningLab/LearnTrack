"""RC3 product regressions. Scripted outputs are engineering fixtures, not research gold."""
import asyncio
import json
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app import models as m
from app.core.db import make_session_factory
from app.datasets.importer import import_pack
from app.graph.memory import InMemoryGraphRepository
from app.main import app
from app.product import api
from app.product.continuity import (context_projection, direct_progress_request, explicit_language,
                                    explicit_targets, profile_record, render_progress, snapshot_view)
from app.product.live import ProductTutoringPipeline
from app.providers.exceptions import ProviderUnavailable
from app.providers.base import RawOutcome
from app.providers.types import FinishReason
from app.services.evidence_analyzer import EvidenceAnalyzer
from app.services.learner_snapshot import ConceptStateView, LearnerSnapshot, load_snapshot
from app.services.tutor_context import TutorConfig, PromptSet
from tests.support.mock_provider import MockProvider
from tests.test_replay_and_pipeline import ob, out


@pytest.mark.parametrize("text,expected", [
    ("I used java work in university so i think we can go with that", "Java"),
    ("I use Java", "Java"), ("I prefer JavaScript", "JavaScript"),
    ("Let's use C++", "C++"), ("Please use Python", "Python"),
    ("I used Java at university", None), ("I don't use Java", None),
    ("I use Java or Python", None), ("How do I use Java?", None),
    ('My teacher said "I use Java"', None), ("What is a stack in Java?", None),
    ("I use Java\n```some code```", None), ("I am using C#", "C#"),
])
def test_explicit_preference_parser(text, expected):
    assert explicit_language(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("okay what do youknow about my array knowledge with perious chat history", True),
    ("what do you know about my array knowledge with previous chat history", True),
    ("tell me first what you know about my knowledge", True),
    ("can you give me the learner state you store about me", True),
    ("show my learning progress", True),
    ("okay with my orevious knowlede what you know about me , and from where i can start learning stack", False),
    ("what do you know about Java", False), ("How can I update my learner state?", False),
])
def test_profile_routing(text, expected):
    assert direct_progress_request(text) == expected


def test_stack_related_not_prerequisite():
    snap = LearnerSnapshot("DSA", {"DSA:D01": ConceptStateView("DSA:D01","DEVELOPING","LIMITED",False,("e",))})
    p = context_projection(snap, explicit_targets("learn stack"), {"programming_language_pref":"Java"}, ["DSA:D01"])
    assert p["optional_related_knowledge"][0]["concept_id"] == "DSA:D01"
    assert p["unknown_count"] == 19
    assert snap.state("DSA:D07").mastery == "UNKNOWN"
    assert "Arrays: developing (limited evidence)" in render_progress(snap, {"programming_language_pref":"Java"}, ["DSA:D01"])
    assert len(snapshot_view(snap)["concepts"]) == 20
    assert PromptSet.load().common.prompt_id == "common_tutor"


@pytest.fixture
def setup_rc3(migrated_db,loaded,monkeypatch):
    engine,_=migrated_db
    factory=make_session_factory(engine)
    with factory() as db:
        import_pack(db,loaded,errata_version="v1.0.1")
        db.commit()
    graph=InMemoryGraphRepository()
    graph.import_domain(loaded.domain_pack,loaded.domain_checksum)
    @contextmanager
    def fake_graph():
        yield graph
    monkeypatch.setattr(api,"sf",lambda:factory)
    monkeypatch.setattr(api,"secret",lambda:"z"*40)
    monkeypatch.setattr(api,"graph",fake_graph)
    api._attempts.clear()
    return factory,graph


HEADERS={"X-LearnTrack-Request":"1"}


def register(c,email):
    body={"email":email,"password":"safe-test-password"}
    assert c.post("/api/v1/auth/register",json=body,headers=HEADERS).status_code==200
    assert c.post("/api/v1/auth/login",json=body,headers=HEADERS).status_code==200


def session(c,title):
    r=c.post("/api/v1/sessions",json={"title":title},headers=HEADERS)
    assert r.status_code==200,r.text
    return r.json()["id"]


def chat(c,sid,text,request_id=None):
    r=c.post(f"/api/v1/sessions/{sid}/chat",headers=HEADERS,json={"text":text,
            "client_request_id":request_id or str(uuid.uuid4()),"assessment_mode":"practice"})
    assert r.status_code==200,r.text
    return r.json()


def trace(c,sid,mid):
    r=c.get(f"/api/v1/sessions/{sid}/pipeline/{mid}")
    assert r.status_code==200,r.text
    return r.json()


def latest(d,stage):
    return [e for e in d["events"] if e["stage"]==stage][-1]


@pytest.mark.postgres
def test_user_report_cross_session_preference_state_stack_and_isolation(setup_rc3,monkeypatch):
    factory,graph=setup_rc3
    a=MockProvider([
        out(intent="OTHER",targets=()),
        out([ob("D01","P","An array stores elements at indexed positions"),
             ob("P02","P","valid indices are 0 through 6")],intent="ANSWERING_TASK",targets=("D01","P02"),new_task=True),
        out(intent="PRACTICE_REQUEST",targets=("D01",)),
        out(intent="PRACTICE_REQUEST",targets=("D07",)),
    ],max_retries=0)
    t=MockProvider([RawOutcome("Tutor reply "+str(i),FinishReason.STOP) for i in range(4)],max_retries=0)
    monkeypatch.setattr(api,"provider_for",lambda component,settings:(a,"analyzer") if component.value=="analyzer" else (t,"tutor"))
    c=TestClient(app)
    register(c,"first@example.invalid")
    first=session(c,"Arrays")
    pref=chat(c,first,"I used java work in university so i think we can go with that")
    assert pref["status"]=="OK",pref
    assert c.get("/api/v1/profile").json()["programming_language_pref"]=="Java"
    answer=chat(c,first,"An array stores elements at indexed positions; for seven elements valid indices are 0 through 6.")
    assert answer["status"]=="OK",answer
    assert len(answer["evidence_ids"])==2
    ta=trace(c,first,answer["student_message_id"])
    assert ta["status"]=="COMPLETED",ta
    st=latest(ta,"state")["details"]
    before=next(c for c in st["before"]["state"]["concepts"] if c["concept_id"]=="DSA:D01")
    after=next(c for c in st["after"]["state"]["concepts"] if c["concept_id"]=="DSA:D01")
    assert (before["mastery"],after["mastery"])==("UNKNOWN","DEVELOPING")
    assert latest(ta,"gate")["details"]["decisive_ids"]
    assert len(ta["calls"])==2
    saved=c.get("/api/v1/learner-state").json()
    # New session; target knowledge survives.
    second=session(c,"Arrays again")
    r=chat(c,second,"hey i need to learn array where from i can start")
    td=trace(c,second,r["student_message_id"])
    prompt=latest(td,"context")["details"]["prompt"]
    assert '"programming_language_pref": "Java"' in prompt["user"]
    assert "Concept: Arrays" in prompt["user"] and "partly demonstrated" in prompt["user"]
    assert prompt["user"]==t.calls[-1][0].messages[0].content
    assert latest(td,"retrieval")["details"]["continuity"]["prior_task"]["excerpt"]=="Tutor reply 1"
    assert len(c.get("/api/v1/evidence").json())==2
    # Stack uses optional prior knowledge, but graph has no mandatory prerequisite.
    third=session(c,"Stacks")
    r=chat(c,third,"with my previous knowledge what you know about me, and from where i can start learning stack")
    td=trace(c,third,r["student_message_id"])
    ids=[x["concept_id"] for x in latest(td,"retrieval")["details"]["continuity"]["optional_related_knowledge"]]
    assert set(ids)=={"DSA:D01","DSA:P02"}
    assert latest(td,"retrieval")["details"]["continuity"]["optional_related_evidence"]
    assert latest(td,"prerequisites")["details"]["findings"]["DSA:D07"]["findings"]==[]
    # Profile-only route never calls a provider and never changes evidence or mastery.
    n_a,n_t=len(a.calls),len(t.calls)
    monkeypatch.setattr(api,"provider_for",lambda *_: pytest.fail("profile read called provider"))
    state_before=c.get("/api/v1/learner-state").json()
    r=chat(c,third,"can you give me the learner state you store about me",request_id="profile-request")
    assert "Arrays: developing" in r["reply"] and "Java" in r["reply"]
    td=trace(c,third,r["student_message_id"])
    assert td["status"]=="COMPLETED" and td["calls"]==[] and td["evidence"]==[]
    assert latest(td,"tutor")["status"]=="SKIPPED"
    assert len(a.calls)==n_a and len(t.calls)==n_t
    assert c.get("/api/v1/learner-state").json()==state_before
    assert chat(c,third,"can you give me the learner state you store about me",request_id="profile-request")["status"]=="DUPLICATE"
    assert c.get(f"/api/v1/sessions/{third}/pipeline").json()[0]["status"]=="COMPLETED"
    # Own profile patch validates and persists; independent account cannot view trace.
    assert c.patch("/api/v1/profile",headers=HEADERS,json={"programming_language_pref":"Python"}).status_code==200
    assert c.get("/api/v1/profile").json()["programming_language_pref"]=="Python"
    assert c.patch("/api/v1/profile",headers=HEADERS,json={"programming_language_pref":None}).status_code==200
    recovered=c.get("/api/v1/profile").json()
    assert recovered["programming_language_pref"] is None and recovered["suggested_programming_language"]=="Java"
    # Read does not silently set the prior preference.
    assert c.get("/api/v1/profile").json()["programming_language_pref"] is None
    other=TestClient(app)
    register(other,"second@example.invalid")
    assert other.get("/api/v1/profile").json()["programming_language_pref"] is None
    assert other.get("/api/v1/learner-state").json()==[]
    assert other.get(f"/api/v1/sessions/{third}/pipeline").status_code==404
    assert other.get(f"/api/v1/sessions/{third}/pipeline/{r['student_message_id']}").status_code==404
    own=session(other,"Other")
    assert other.get(f"/api/v1/sessions/{own}/pipeline/{r['student_message_id']}").status_code==404
    assert c.get(f"/api/v1/sessions/{third}/pipeline/{answer['student_message_id']}").status_code==404


@pytest.mark.postgres
def test_tutor_failure_retry_and_legacy_trace(setup_rc3):
    factory,graph=setup_rc3
    advisor=MockProvider([out([ob("D01","P","An array stores elements at indexed positions")],
                              intent="ANSWERING_TASK",targets=("D01",),new_task=True)],max_retries=0)
    tutor=MockProvider([ProviderUnavailable("failure",provider="mock",status_code=503),
                        RawOutcome("Retried",FinishReason.STOP)],max_retries=0)
    with factory() as db:
        u=m.User(email="r@example.invalid",password_hash="not-used",role="STUDENT");db.add(u);db.flush()
        st=m.Student(pseudonym="retry",user_id=u.id);db.add(st);db.flush()
        db.add(m.StudentDomain(student_id=st.id,domain_id="DSA",graph_version=1))
        sess=m.Session(student_id=st.id,domain_id="DSA");db.add(sess);db.commit();student_id,sid=st.id,sess.id
    p=ProductTutoringPipeline(factory,graph,EvidenceAnalyzer(advisor,"a",graph),tutor,TutorConfig("mock","t",1024,None))
    r=asyncio.run(p.handle(student_id=student_id,session_id=sid,domain_id="DSA",
                           text="An array stores elements at indexed positions",client_request_id="one"))
    assert r.status=="TUTOR_FAILED" and r.evidence_ids
    with factory() as db:
        state=load_snapshot(db,student_id,"DSA").fingerprint()
        assert db.get(m.ProductTurnTrace,r.student_message_id).status=="FAILED"
    r2=asyncio.run(p.retry_tutor(student_id=student_id,session_id=sid,domain_id="DSA",student_message_id=r.student_message_id))
    assert r2.status=="OK"
    with factory() as db:
        assert load_snapshot(db,student_id,"DSA").fingerprint()==state
        journal=db.get(m.ProductTurnTrace,r.student_message_id)
        assert journal.status=="COMPLETED" and any(e["stage"]=="retry" for e in journal.events)
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence))==1
        assert db.scalar(select(func.count()).select_from(m.TutorRun).where(m.TutorRun.purpose=="ANALYZER"))==1
        from app.product.live_trace import inspect_turn
        d=inspect_turn(db,student_id,sid,db.get(m.Message,r.student_message_id))
        assert len(d["calls"])==3
        # Legacy turn still exposes exact ID-correlated calls, never invented snapshots.
        db.delete(journal);db.commit()
        d=inspect_turn(db,student_id,sid,db.get(m.Message,r.student_message_id))
        assert d["status"]=="LEGACY" and not d["events"] and len(d["calls"])==3


@pytest.mark.postgres
def test_upgrade_from_rc2_preserves_records(migrated_db,loaded):
    """Migrate 0004 -> 0005 over populated existing tables (never a production database)."""
    from alembic import command
    engine,cfg=migrated_db
    command.downgrade(cfg,"0004")
    factory=make_session_factory(engine)
    with factory() as db:
        import_pack(db,loaded,errata_version="v1.0.1")
        # Use 0004-era SQL, not the latest ORM (which knows pilot columns from 0006).
        from sqlalchemy import text
        user_id=uuid.uuid4()
        db.execute(text("INSERT INTO users (id,email,password_hash,role) VALUES (:id,:email,:pw,'STUDENT')"),
                   {"id":user_id,"email":"preserve@example.invalid","pw":"fixture"})
        st=m.Student(pseudonym="migration",user_id=user_id,programming_language_pref="Java");db.add(st);db.flush()
        db.add(m.LearnerState(student_id=st.id,domain_id="DSA",concept_id="DSA:D01",
                              mastery="DEVELOPING",evidence_sufficiency="LIMITED",conflict=False,
                              recent_decisive=[],policy_version="v1"))
        sess=m.Session(student_id=st.id,domain_id="DSA",title="Old chat");db.add(sess);db.flush()
        db.add(m.Message(session_id=sess.id,seq=1,role="student",content="Old message"))
        db.commit()
        student_id,sid=st.id,sess.id
    command.upgrade(cfg,"head")
    with factory() as db:
        assert db.get(m.Student,student_id).programming_language_pref=="Java"
        assert db.get(m.Session,sid).title=="Old chat"
        assert db.scalar(select(m.Message.content).where(m.Message.session_id==sid))=="Old message"
        assert load_snapshot(db,student_id,"DSA").state("DSA:D01").mastery=="DEVELOPING"
        assert db.scalar(select(func.count()).select_from(m.ProductTurnTrace))==0
        assert db.get(m.User,user_id).is_tester is False
        assert db.scalar(select(func.count()).select_from(m.PilotRequest))==0


@pytest.mark.postgres
def test_provider_setup_failure_is_visible_and_not_evidence(setup_rc3,monkeypatch):
    from app.providers.exceptions import ConfigurationError
    def fail(*_):
        raise ConfigurationError("secret-not-for-export")
    monkeypatch.setattr(api,"provider_for",fail)
    c=TestClient(app);register(c,"preflight@example.invalid");sid=session(c,"Setup")
    r=c.post(f"/api/v1/sessions/{sid}/chat",headers=HEADERS,
             json={"text":"Learn arrays","client_request_id":"setup","assessment_mode":"practice"})
    assert r.status_code==503
    turns=c.get(f"/api/v1/sessions/{sid}/pipeline").json()
    assert len(turns)==1 and turns[0]["status"]=="FAILED"
    d=trace(c,sid,turns[0]["message_id"])
    assert latest(d,"setup")["details"]["error_type"]=="ConfigurationError"
    assert "secret-not-for-export" not in json.dumps(d)
    assert d["evidence"]==[] and d["calls"]==[]
    assert c.get("/api/v1/learner-state").json()==[]
    a=MockProvider([out(intent="PRACTICE_REQUEST",targets=("D01",))],max_retries=0)
    t=MockProvider([RawOutcome("Ready",FinishReason.STOP)],max_retries=0)
    monkeypatch.setattr(api,"provider_for",lambda component,settings:(a,"analyzer") if component.value=="analyzer" else (t,"tutor"))
    retry=c.post(f"/api/v1/sessions/{sid}/retry",headers=HEADERS,
                 json={"message_id":turns[0]["message_id"],"assessment_mode":"practice"})
    assert retry.status_code==200 and retry.json()["status"]=="OK"
    assert len(a.calls)==len(t.calls)==1
    assert len(c.get(f"/api/v1/sessions/{sid}/pipeline").json())==1
    d=trace(c,sid,turns[0]["message_id"])
    assert d["status"]=="COMPLETED" and latest(d,"analysis")["status"]=="DONE"
