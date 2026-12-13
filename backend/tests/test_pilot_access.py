"""Deployment-only functionality. Real PostgreSQL; mocked provider; no paid calls."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app import models as m
from app.main import app
from app.product import api, pilot_access as pilot
from app.providers.base import RawOutcome
from app.providers.types import FinishReason
from app.providers.exceptions import ProviderUnavailable
from tests.support.mock_provider import MockProvider
from tests.test_replay_and_pipeline import out
from tests.test_rc3_continuity import setup_rc3, HEADERS, session


@pytest.fixture(autouse=True)
def config(monkeypatch):
    for key,value in {"PILOT_ACCESS_ENABLED":"true","PILOT_PUBLIC_LIMIT":"10",
                      "PILOT_DAILY_TURN_LIMIT":"0","PILOT_MAX_RETRIES":"2",
                      "PILOT_INVITE_ONLY":"false","PILOT_REQUIRE_NOTICE":"true",
                      "ALLOW_STUDENT_REGISTRATION":"true","COOKIE_SECURE":"false"}.items():
        monkeypatch.setenv(key,value)


def register(c, email, code=None, ack=True, login=True):
    payload={"email":email,"password":"safe-test-password","tester_code":code,"accept_pilot_notice":ack}
    r=c.post("/api/v1/auth/register",json=payload,headers=HEADERS)
    if r.status_code==200 and login:
        assert c.post("/api/v1/auth/login",json=payload,headers=HEADERS).status_code==200
    return r


def send(c,sid,tid=None,message="Give me a Java arrays question"):
    return c.post(f"/api/v1/sessions/{sid}/chat",headers=HEADERS,json={
        "text":message,"client_request_id":tid or str(uuid.uuid4()),"assessment_mode":"practice"})


def providers(monkeypatch, count=20):
    a=MockProvider([out(intent="PRACTICE_REQUEST",targets=("D01",)) for _ in range(count)],max_retries=0)
    t=MockProvider([RawOutcome("Try this array question.",FinishReason.STOP) for _ in range(count)],max_retries=0)
    monkeypatch.setattr(api,"provider_for",lambda component,settings:(a,"analyzer") if component.value=="analyzer" else (t,"tutor"))
    return a,t


@pytest.mark.postgres
def test_standard_10_across_sessions_and_free_profile(setup_rc3,monkeypatch):
    factory,_=setup_rc3
    a,t=providers(monkeypatch)
    c=TestClient(app)
    assert register(c,"standard@example.invalid").status_code==200
    s1=session(c,"1");s2=session(c,"2")
    for i in range(10):
        r=send(c,s1 if i<5 else s2,f"unique-{i}")
        assert r.status_code==200,r.text
    assert c.get("/api/v1/access").json()=={"tier":"STANDARD","limit":10,"used":10,"remaining":0,"unlimited":False,"enabled":True}
    assert send(c,s2,"unique-9").json()["status"]=="DUPLICATE"
    assert send(c,s2,"unique-9","different content").status_code==409
    assert send(c,s2,"eleven").status_code==429
    assert len(a.calls)==10 and len(t.calls)==10
    r=send(c,s2,"read","can you give me the learner state you store about me")
    assert r.status_code==200 and len(a.calls)==10
    assert c.get("/api/v1/access").json()["used"]==10
    assert c.get("/api/v1/learner-state").status_code==200
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(m.PilotRequest))==10
        assert db.scalar(select(func.count()).select_from(m.PilotUsageEvent))==10


@pytest.mark.postgres
def test_invites_hash_once_and_unlimited(setup_rc3,monkeypatch):
    factory,_=setup_rc3
    with factory() as db:
        codes=pilot.create_invites(db)
        assert len(codes)==len(set(codes))==25
        assert all(x.startswith("LT-") and len(x)==35 for x in codes)
        assert set(codes).isdisjoint(set(db.scalars(select(m.PilotInvite.code_hash))))
        with pytest.raises(ValueError): pilot.create_invites(db)
    a,t=providers(monkeypatch)
    c=TestClient(app)
    assert register(c,"invalid@example.invalid","LT-MADEUP").status_code==422
    assert register(c,"noack@example.invalid",codes[0],ack=False).status_code==422
    assert register(c,"tester@example.invalid",codes[0]).json()["is_tester"] is True
    assert register(TestClient(app),"reuse@example.invalid",codes[0]).status_code==422
    sid=session(c,"tester")
    for i in range(11):
        assert send(c,sid,f"tester-{i}").status_code==200
    access=c.get("/api/v1/access").json()
    assert access["unlimited"] and access["used"]==11 and access["remaining"] is None
    assert c.get("/api/v1/admin/invites").status_code==403
    assert c.get("/api/v1/research/experiments").status_code==403
    with factory() as db:
        u=db.scalar(select(m.User).where(m.User.email=="tester@example.invalid"))
        inv=db.scalar(select(m.PilotInvite).where(m.PilotInvite.code_hash==pilot.invite_hash(codes[0])))
        assert inv.claimed_by==u.id and inv.claimed_at and u.pilot_notice_acknowledged_at


@pytest.mark.postgres
def test_invite_claim_atomic_and_failed_registration_does_not_consume(setup_rc3):
    factory,_=setup_rc3
    with factory() as db: codes=pilot.create_invites(db)
    c=TestClient(app)
    assert register(c,"taken@example.invalid",login=False).status_code==200
    assert register(c,"taken@example.invalid",codes[0],login=False).status_code==409
    assert register(c,"other@example.invalid",codes[0],login=False).status_code==200
    def attempt(n):
        return register(TestClient(app),f"race{n}@example.invalid",codes[1],login=False).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses=list(pool.map(attempt,[1,2]))
    assert sorted(statuses)==[200,422]


@pytest.mark.postgres
def test_shared_daily_cap_and_invite_only(setup_rc3,monkeypatch):
    factory,_=setup_rc3
    with factory() as db: codes=pilot.create_invites(db)
    monkeypatch.setenv("PILOT_INVITE_ONLY","true")
    monkeypatch.setenv("PILOT_DAILY_TURN_LIMIT","2")
    a,t=providers(monkeypatch)
    c,d=TestClient(app),TestClient(app)
    assert register(c,"standard@example.invalid").status_code==403
    assert register(c,"one@example.invalid",codes[0]).status_code==200
    assert register(d,"two@example.invalid",codes[1]).status_code==200
    s1=session(c,"a");s2=session(d,"b")
    assert send(c,s1).status_code==200
    assert send(d,s2).status_code==200
    assert send(c,s1).status_code==429
    assert len(a.calls)==len(t.calls)==2
    assert send(c,s1,message="show my learning progress").status_code==200


@pytest.mark.postgres
def test_provider_setup_failure_retries_bounded(setup_rc3,monkeypatch):
    factory,_=setup_rc3
    c=TestClient(app)
    assert register(c,"failure@example.invalid").status_code==200
    sid=session(c,"failure")
    def fail(*args):
        raise ProviderUnavailable("fixture offline")
    monkeypatch.setattr(api,"provider_for",fail)
    r=send(c,sid,"failed")
    assert r.status_code==503,r.text
    assert c.get("/api/v1/access").json()["used"]==1
    mid=c.get(f"/api/v1/sessions/{sid}/messages").json()[-1]["id"]
    for _ in range(2):
        r=c.post(f"/api/v1/sessions/{sid}/retry",json={"message_id":mid},headers=HEADERS)
        assert r.status_code==503,r.text
    assert c.post(f"/api/v1/sessions/{sid}/retry",json={"message_id":mid},headers=HEADERS).status_code==429
    assert c.get("/api/v1/access").json()["used"]==1
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(m.PilotUsageEvent))==3


@pytest.mark.postgres
def test_admin_controls_and_revocation(setup_rc3):
    factory,_=setup_rc3
    from app.product.security import hash_password
    with factory() as db:
        codes=pilot.create_invites(db)
        db.add(m.User(email="admin@example.invalid",password_hash=hash_password("safe-test-password"),role="ADMIN"))
        db.commit()
        iid=db.scalar(select(m.PilotInvite.id).where(m.PilotInvite.code_hash==pilot.invite_hash(codes[0])))
    admin,c=TestClient(app),TestClient(app)
    assert admin.post("/api/v1/auth/login",json={"email":"admin@example.invalid","password":"safe-test-password"},headers=HEADERS).status_code==200
    rows=admin.get("/api/v1/admin/invites").json()
    assert len(rows)==25 and "code_hash" not in rows[0]
    assert admin.post(f"/api/v1/admin/invites/{iid}/revoke",headers=HEADERS).status_code==200
    assert register(c,"revoked@example.invalid",codes[0]).status_code==422
    new=register(c,"new@example.invalid",codes[1]).json()
    assert c.get("/api/v1/access").json()["unlimited"] is True
    assert admin.patch(f"/api/v1/admin/users/{new['id']}/tester",json={"is_tester":False},headers=HEADERS).status_code==200
    assert c.get("/api/v1/access").json()["remaining"]==10
    assert c.patch(f"/api/v1/admin/users/{new['id']}/tester",json={"is_tester":True},headers=HEADERS).status_code==403


def test_public_landing_and_workspace(monkeypatch):
    monkeypatch.setattr(api,"secret",lambda:"z"*40)
    c=TestClient(app)
    root=c.get("/")
    assert root.status_code==200 and "Context-aware learner state prompt transformation" in root.text
    assert 'href="/workspace.html?mode=register"' in root.text
    assert c.get("/workspace.html").status_code==200
    assert c.get("/privacy.html").status_code==200
    assert c.get("/api/v1/access").status_code==401
    assert c.get("/api/v1/admin/invites").status_code==401


@pytest.mark.postgres
def test_concurrent_daily_and_account_admission(setup_rc3,monkeypatch):
    """Exercise transaction locks directly, without relying on client/UI serialization."""
    factory,_=setup_rc3
    from fastapi import HTTPException
    c,d=TestClient(app),TestClient(app)
    u=register(c,"concurrent1@example.invalid").json()["id"]
    v=register(d,"concurrent2@example.invalid").json()["id"]
    s1=session(c,"1");s2=session(c,"2");s3=session(d,"3")
    def admit_one(args):
        uid,sid,tid=args
        with factory() as db:
            try:
                pilot.admit(db,uuid.UUID(uid),uuid.UUID(sid),tid,"question")
                return 200
            except HTTPException as e:
                return e.status_code
    monkeypatch.setenv("PILOT_PUBLIC_LIMIT","1")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(admit_one,[(u,s1,"first"),(u,s2,"second")]))==[200,429]
    monkeypatch.setenv("PILOT_PUBLIC_LIMIT","10")
    monkeypatch.setenv("PILOT_DAILY_TURN_LIMIT","2")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(admit_one,[(u,s1,"third"),(v,s3,"fourth")]))==[200,429]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(m.PilotUsageEvent))==2
