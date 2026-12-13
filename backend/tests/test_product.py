import uuid
from types import SimpleNamespace
from fastapi.testclient import TestClient
from app.main import app
from app.product import api
from app.product.security import hash_password, verify_password, issue_token, read_token
from app.product.live import ProductTutoringPipeline
from app.services.evidence_analyzer import DialogueTurn
import pytest


def test_password_hash_and_token():
    p='Correct-long-password'; a=hash_password(p); b=hash_password(p)
    assert a!=b and p not in a and verify_password(p,a) and not verify_password('wrong',a)
    uid=uuid.uuid4(); t=issue_token(uid,'x'*40)
    assert read_token(t,'x'*40)==uid
    with pytest.raises(ValueError): read_token(t+'x','x'*40)
    with pytest.raises(ValueError): read_token(issue_token(uid,'x'*40,ttl=-1),'x'*40)


def test_web_routes_and_auth(monkeypatch):
    monkeypatch.setattr(api,'secret',lambda:'a'*40)
    c=TestClient(app)
    assert 'LearnTrack' in c.get('/').text
    assert c.get('/app.js').status_code==200
    assert c.get('/api/v1/sessions').status_code==401
    assert c.get('/api/v1/research/experiments').status_code==401
    assert c.post('/api/v1/auth/login',json={'email':'x@y.com','password':'wrong'}).status_code==403


def test_student_cannot_access_research():
    app.dependency_overrides[api.current_user]=lambda:SimpleNamespace(role='STUDENT',id=uuid.uuid4())
    try:
        c=TestClient(app)
        assert c.get('/api/v1/research/experiments').status_code==403
        assert c.get('/api/v1/admin/users').status_code==403
    finally: app.dependency_overrides.clear()


def test_live_dialogue_keeps_current_opportunity():
    p=object.__new__(ProductTutoringPipeline); p.recent_exchanges=2
    rows=[DialogueTurn('student' if i%2 else 'assistant',str(i)) for i in range(12)]
    assert p._dialogue(rows)==rows[-4:]
    assert p._dialogue(rows,rows[-8:])==rows[-8:]


@pytest.mark.postgres
def test_real_database_student_session_isolation(migrated_db,loaded,monkeypatch):
    from app.datasets.importer import import_pack
    from app.core.db import make_session_factory
    engine,_=migrated_db; factory=make_session_factory(engine)
    with factory() as db: import_pack(db,loaded,errata_version='v1.0.1')
    monkeypatch.setattr(api,'sf',lambda:factory); monkeypatch.setattr(api,'secret',lambda:'z'*40)
    headers={'X-LearnTrack-Request':'1'}
    a,b=TestClient(app),TestClient(app)
    for c,email in [(a,'a@example.com'),(b,'b@example.com')]:
        payload={'email':email,'password':'some-safe-password'}
        assert c.post('/api/v1/auth/register',json=payload,headers=headers).status_code==200
        assert c.post('/api/v1/auth/login',json=payload,headers=headers).status_code==200
    sid=a.post('/api/v1/sessions',json={'title':'Private'},headers=headers).json()['id']
    assert a.get(f'/api/v1/sessions/{sid}/messages').status_code==200
    assert b.get(f'/api/v1/sessions/{sid}/messages').status_code==404
