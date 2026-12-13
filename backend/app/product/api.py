"""Authenticated product API. Research-only operations are kept away from real learner records."""
from __future__ import annotations
import hashlib
import io
import os
import re
import tempfile
import time
import uuid
import zipfile
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, text
from sqlalchemy.exc import IntegrityError
from app import models as m
from app.core.config import get_settings, Component
from app.core.db import make_engine, make_session_factory
from app.providers.factory import provider_for, build_provider
from app.providers.exceptions import ProviderError
from app.services.evidence_analyzer import EvidenceAnalyzer
from app.services.tutor_context import TutorConfig
from app.experiments.config import ExperimentConfig
from app.experiments.runner import ExperimentService
from .live import ProductTutoringPipeline
from .continuity import LANGUAGES, DEPTHS, profile_record, direct_progress_request, recent_topics, preference_suggestion
from .profile_reply import reply_to_progress, retry_progress
from .live_trace import LiveTrace, list_turns, inspect_turn
from app.services import opportunity_manager as om
from .security import hash_password, verify_password, issue_token, read_token
from . import pilot_access as pilot
from datetime import datetime, timezone
from threading import Lock

router = APIRouter(prefix='/api/v1')
COOKIE = 'learntrack_session'
_attempts = defaultdict(deque)
_attempts_lock = Lock()

@lru_cache
def sf():
    return make_session_factory(make_engine(get_settings().database_url))

@contextmanager
def graph():
    from app.graph.neo4j_repo import Neo4jGraphRepository
    s = get_settings()
    g = Neo4jGraphRepository.connect(s.neo4j_uri, s.neo4j_username, s.neo4j_password.get_secret_value())
    try:
        yield g
    finally:
        g.close()


def secret():
    value = get_settings().auth_secret.get_secret_value()
    if len(value) < 32 or value == 'change-me':
        raise HTTPException(503, 'Set AUTH_SECRET to a random value of at least 32 characters in .env.')
    return value


def csrf(request: Request):
    if request.headers.get('X-LearnTrack-Request') != '1':
        raise HTTPException(403, 'Missing same-origin request header')


def current_user(request: Request):
    try:
        uid = read_token(request.cookies.get(COOKIE, ''), secret())
    except (ValueError, KeyError, TypeError):
        raise HTTPException(401, 'Sign in first')
    with sf()() as db:
        u = db.get(m.User, uid)
        if u is None:
            raise HTTPException(401, 'Account not found')
        return u


def research_user(u=Depends(current_user)):
    if u.role not in ('RESEARCHER', 'ADMIN'):
        raise HTTPException(403, 'Researcher access required')
    return u


def admin_user(u=Depends(current_user)):
    if u.role != 'ADMIN':
        raise HTTPException(403, 'Administrator access required')
    return u


def student(db, u):
    if u.role != 'STUDENT':
        raise HTTPException(403, 'Student account required')
    s = db.scalar(select(m.Student).where(m.Student.user_id == u.id, m.Student.is_experimental.is_(False)))
    if s is None:
        raise HTTPException(403, 'Student profile not found')
    return s


def own_session(db, u, sid):
    st = student(db, u)
    row = db.get(m.Session, sid)
    if not row or row.student_id != st.id:
        raise HTTPException(404, 'Session not found')
    return st, row


def fields(row, *names):
    return {n: getattr(row, n) for n in names}


def row_dict(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


def throttle(request):
    key = request.client.host if request.client else 'local'
    now = time.monotonic()
    with _attempts_lock:
        # Bound ephemeral auth-rate state; keyed by proxy-verified client IP in Azure.
        if len(_attempts) >= 4096:
            for old_key in list(_attempts):
                if not _attempts[old_key] or _attempts[old_key][-1] < now - 60:
                    del _attempts[old_key]
            if len(_attempts) >= 4096 and key not in _attempts:
                raise HTTPException(429, 'Authentication busy; retry shortly')
        q = _attempts[key]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= 12:
            raise HTTPException(429, 'Too many authentication requests; try again shortly')
        q.append(now)


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)

class Registration(Credentials):
    tester_code: str | None = Field(default=None, max_length=100)
    accept_pilot_notice: bool = False

class Account(Credentials):
    role: Literal['STUDENT','RESEARCHER','REVIEWER','ADMIN'] = 'STUDENT'


def create_account(db, creds, role, invite=None):
    email = creds.email.strip().lower()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email) or len(creds.password) < 12:
        raise HTTPException(422, 'Use a valid email address and a password of at least 12 characters')
    u = m.User(email=email, password_hash=hash_password(creds.password), role=role, is_tester=invite is not None,
               pilot_notice_acknowledged_at=datetime.now(timezone.utc) if getattr(creds,"accept_pilot_notice",False) else None)
    db.add(u)
    try:
        db.flush()
        if role == 'STUDENT':
            st = m.Student(user_id=u.id, pseudonym='S-' + uuid.uuid4().hex[:12], is_experimental=False)
            db.add(st); db.flush()
            db.add(m.StudentDomain(student_id=st.id, domain_id='DSA', graph_version=1))
        if invite is not None:
            invite.claimed_by = u.id
            invite.claimed_at = datetime.now(timezone.utc)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Account could not be created; email may already exist')
    return u


@router.post('/auth/register', dependencies=[Depends(csrf)])
def register(body: Registration, request: Request):
    secret(); throttle(request)
    if os.getenv('ALLOW_STUDENT_REGISTRATION', 'true').lower() != 'true':
        raise HTTPException(403, 'Registration disabled')
    if pilot.notice_required() and not body.accept_pilot_notice:
        raise HTTPException(422, 'Please acknowledge the pilot privacy and usage notice.')
    with sf()() as db:
        invite = pilot.lock_invite(db, body.tester_code) if body.tester_code and body.tester_code.strip() else None
        if os.getenv('PILOT_INVITE_ONLY','false').lower() == 'true' and invite is None:
            raise HTTPException(403, 'A tester code is required while the pilot is invite-only.')
        return fields(create_account(db, body, 'STUDENT', invite), 'id','email','role','is_tester')

@router.post('/auth/login', dependencies=[Depends(csrf)])
def login(body: Credentials, request: Request, response: Response):
    sec = secret(); throttle(request)
    with sf()() as db:
        u = db.scalar(select(m.User).where(m.User.email == body.email.strip().lower()))
        if u is None or not verify_password(body.password, u.password_hash):
            raise HTTPException(401, 'Invalid credentials')
        response.set_cookie(COOKIE, issue_token(u.id, sec), httponly=True, samesite='strict',
                            secure=os.getenv('COOKIE_SECURE','false').lower()=='true', max_age=28800, path='/')
        return fields(u, 'id','email','role','is_tester')

@router.post('/auth/logout', dependencies=[Depends(csrf)])
def logout(response: Response):
    response.delete_cookie(COOKIE, path='/')
    return {'ok': True}

@router.get('/auth/me')
def me(u=Depends(current_user)):
    return fields(u,'id','email','role','is_tester')

@router.get('/admin/users')
def users(u=Depends(admin_user)):
    with sf()() as db:
        return [fields(x,'id','email','role','is_tester','created_at') for x in db.scalars(select(m.User).order_by(m.User.created_at))]

@router.post('/admin/users', dependencies=[Depends(csrf)])
def new_user(body: Account, u=Depends(admin_user)):
    with sf()() as db:
        return fields(create_account(db,body,body.role),'id','email','role')

@router.get('/access')
def access(u=Depends(current_user)):
    if u.role != 'STUDENT':
        raise HTTPException(403, 'Student account required')
    with sf()() as db:
        return pilot.quota(db, db.get(m.User, u.id))


@router.get('/admin/invites')
def invites(u=Depends(admin_user)):
    with sf()() as db:
        return [fields(x, 'id','claimed_by','claimed_at','revoked_at','created_at') for x in
                db.scalars(select(m.PilotInvite).order_by(m.PilotInvite.created_at, m.PilotInvite.id))]


@router.post('/admin/invites/{iid}/revoke', dependencies=[Depends(csrf)])
def revoke_invite(iid:uuid.UUID, u=Depends(admin_user)):
    with sf()() as db:
        row=db.scalar(select(m.PilotInvite).where(m.PilotInvite.id==iid).with_for_update())
        if row is None:
            raise HTTPException(404, 'Invitation not found')
        if row.claimed_by:
            raise HTTPException(409, 'Already redeemed; change the account access instead.')
        row.revoked_at=datetime.now(timezone.utc)
        db.commit()
        return {'ok':True}


class TesterAccess(BaseModel):
    is_tester: bool


@router.patch('/admin/users/{uid}/tester', dependencies=[Depends(csrf)])
def set_tester(uid:uuid.UUID, body:TesterAccess, u=Depends(admin_user)):
    with sf()() as db:
        row=db.scalar(select(m.User).where(m.User.id==uid).with_for_update())
        if not row or row.role!='STUDENT':
            raise HTTPException(404, 'Student account not found')
        row.is_tester=body.is_tester
        db.commit()
        return fields(row,'id','email','role','is_tester')


class SessionBody(BaseModel):
    title: str = Field(default='DSA study session', min_length=1, max_length=200)

@router.get('/sessions')
def sessions(u=Depends(current_user)):
    with sf()() as db:
        st=student(db,u)
        return [fields(x,'id','title','started_at') for x in db.scalars(select(m.Session).where(m.Session.student_id==st.id).order_by(m.Session.started_at.desc()))]

@router.post('/sessions', dependencies=[Depends(csrf)])
def new_session(body: SessionBody, u=Depends(current_user)):
    with sf()() as db:
        st=student(db,u); row=m.Session(student_id=st.id,domain_id='DSA',title=body.title)
        db.add(row); db.commit(); return fields(row,'id','title','started_at')

@router.patch('/sessions/{sid}', dependencies=[Depends(csrf)])
def rename(sid:uuid.UUID, body:SessionBody, u=Depends(current_user)):
    with sf()() as db:
        _,row=own_session(db,u,sid); row.title=body.title; db.commit(); return fields(row,'id','title')

@router.get('/sessions/{sid}/messages')
def messages(sid:uuid.UUID,u=Depends(current_user)):
    with sf()() as db:
        own_session(db,u,sid)
        return [fields(x,'id','role','content','seq','created_at') for x in db.scalars(select(m.Message).where(m.Message.session_id==sid).order_by(m.Message.seq))]

class ChatBody(BaseModel):
    text: str = Field(min_length=1,max_length=16000)
    client_request_id: str = Field(min_length=1,max_length=64)
    assessment_mode: Literal['practice','verified_assessment'] | None = None

class RetryBody(BaseModel):
    message_id: uuid.UUID
    assessment_mode: Literal['practice','verified_assessment'] | None = None

async def run_chat(u,sid,body,retry=False):
    s=get_settings()
    with sf()() as db:
        st,row=own_session(db,u,sid); student_id=st.id; domain_id=row.domain_id
        if retry:
            msg=db.get(m.Message,body.message_id)
            if not msg or msg.session_id!=sid or msg.role!='student':
                raise HTTPException(404,'Message not found')
            latest=db.scalar(select(m.Message.id).where(m.Message.session_id==sid).order_by(m.Message.seq.desc()).limit(1))
            if latest!=msg.id:
                raise HTTPException(409,'Only the latest unanswered message can be retried')
    # Serialize live interactions across sessions for each student. The lock is released even on failure.
    key=int.from_bytes(hashlib.sha256(b'live:'+student_id.bytes).digest()[:8],'big',signed=True)
    with sf().kw['bind'].connect() as conn:
        if not conn.execute(text('SELECT pg_try_advisory_lock(:k)'),{'k':key}).scalar():
            raise HTTPException(409,'A tutoring request is already running for this student')
        pipeline_started = False
        try:
            if retry:
                with sf()() as db:
                    latest=db.scalar(select(m.Message.id).where(m.Message.session_id==sid).order_by(m.Message.seq.desc()).limit(1))
                    if latest!=body.message_id:
                        raise HTTPException(409,'Message has already been answered')
            # Explicit own-profile reads are database-backed, not provider-generated.
            if retry:
                with sf()() as db:
                    retry_text = db.get(m.Message, body.message_id).content
                if direct_progress_request(retry_text):
                    return asdict(retry_progress(sf(), student_id, sid, domain_id, body.message_id))
            elif direct_progress_request(body.text):
                return asdict(reply_to_progress(sf(), student_id, sid, domain_id, body.text, body.client_request_id))
            with sf()() as db:
                if retry:
                    existing = db.get(m.Message, body.message_id)
                    pilot.admit(db, u.id, sid, existing.client_request_id, existing.content, retry=True)
                else:
                    if not pilot.admit(db, u.id, sid, body.client_request_id, body.text):
                        msg = db.scalar(select(m.Message).where(m.Message.session_id==sid, m.Message.client_request_id==body.client_request_id))
                        from .live import TurnOutcome
                        return asdict(TurnOutcome("DUPLICATE", msg.id))
            with graph() as g:
                ap,am=provider_for(Component.ANALYZER,s); tp,tm=provider_for(Component.TUTOR,s)
                analyzer=EvidenceAnalyzer(ap,am,g,max_tokens=s.analyzer_max_output_tokens,temperature=s.analyzer_temperature)
                pipeline=ProductTutoringPipeline(sf(),g,analyzer,tp,TutorConfig(tp.name,tm,s.tutor_max_output_tokens,s.tutor_temperature),
                    max_depth=s.prerequisite_max_depth,policy_version=s.mastery_policy_version,
                    assessment_mode=body.assessment_mode,recent_exchanges=max(1,min(s.recent_dialogue_exchanges,20)))
                pipeline_started = True
                if retry:
                    out=await pipeline.retry_tutor(student_id=student_id,session_id=sid,domain_id=domain_id,student_message_id=body.message_id)
                else:
                    out=await pipeline.handle(student_id=student_id,session_id=sid,domain_id=domain_id,text=body.text,client_request_id=body.client_request_id)
                return asdict(out)
        except ProviderError as exc:
            if not pipeline_started:
                # Persist failed preflight without evidence so the learner can inspect/retry.
                with sf()() as db:
                    if retry:
                        mid = body.message_id
                        created = True
                    else:
                        msg, created = om.record_message(db, sid, "student", body.text, body.client_request_id)
                        mid = msg.id
                        if created:
                            LiveTrace.start(db, mid, "TUTOR")
                    if created:
                        recorder = LiveTrace(sf(), mid)
                        if retry:
                            recorder.mark("retry", "RUNNING", db=db, reason="Provider initialization retry")
                        recorder.mark("setup", "FAILED", db=db, terminal="FAILED",
                                      error_type=type(exc).__name__, provider_status=exc.status_code)
                        recorder.mark("state", "SKIPPED", db=db, reason="Provider setup failed before evidence analysis")
                    db.commit()
            raise HTTPException(503, f'AI provider unavailable: {type(exc).__name__}. Check model, API key and quota.')
        finally:
            conn.execute(text('SELECT pg_advisory_unlock(:k)'),{'k':key})

@router.post('/sessions/{sid}/chat',dependencies=[Depends(csrf)])
async def chat(sid:uuid.UUID,body:ChatBody,u=Depends(current_user)):
    return await run_chat(u,sid,body)

@router.post('/sessions/{sid}/retry',dependencies=[Depends(csrf)])
async def retry(sid:uuid.UUID,body:RetryBody,u=Depends(current_user)):
    return await run_chat(u,sid,body,True)

class ProfileBody(BaseModel):
    programming_language_pref: str | None = Field(default=None, max_length=32)
    language_pref: str | None = Field(default=None, max_length=16)
    explanation_depth_pref: str | None = Field(default=None, max_length=32)


@router.get('/profile')
def get_profile(u=Depends(current_user)):
    with sf()() as db:
        st = student(db, u)
        return {**profile_record(st), "recent_topics": recent_topics(db, st.id, "DSA"),
                "programming_languages": LANGUAGES, "explanation_depths": DEPTHS,
                "suggested_programming_language": preference_suggestion(db, st.id) if not st.programming_language_pref else None}


@router.patch('/profile', dependencies=[Depends(csrf)])
def patch_profile(body: ProfileBody, u=Depends(current_user)):
    updates = body.model_dump(exclude_unset=True)
    for k, v in updates.items():
        if isinstance(v, str):
            updates[k] = v.strip() or None
    if updates.get("programming_language_pref") not in (*LANGUAGES, None):
        raise HTTPException(422, "Choose a supported programming language.")
    if updates.get("explanation_depth_pref") not in (*DEPTHS, None):
        raise HTTPException(422, "Choose a supported explanation depth.")
    lang = updates.get("language_pref")
    if lang and not re.fullmatch(r"[a-zA-Z][a-zA-Z -]{0,15}", lang):
        raise HTTPException(422, "Enter a language name, such as English or Sinhala.")
    with sf()() as db:
        st = student(db, u)
        for k, v in updates.items():
            setattr(st, k, v)
        db.commit()
        return profile_record(st)


@router.get('/sessions/{sid}/pipeline')
def pipeline_turns(sid: uuid.UUID, u=Depends(current_user)):
    with sf()() as db:
        st, _ = own_session(db, u, sid)
        return list_turns(db, st.id, sid)


@router.get('/sessions/{sid}/pipeline/{mid}')
def pipeline_detail(sid: uuid.UUID, mid: uuid.UUID, u=Depends(current_user)):
    with sf()() as db:
        st, _ = own_session(db, u, sid)
        msg = db.get(m.Message, mid)
        if msg is None or msg.session_id != sid or msg.role != "student":
            raise HTTPException(404, "Student turn not found")
        return inspect_turn(db, st.id, sid, msg)


@router.get('/learner-state')
def states(u=Depends(current_user)):
    with sf()() as db:
        st=student(db,u)
        return [row_dict(x) for x in db.scalars(select(m.LearnerState).where(m.LearnerState.student_id==st.id))]

@router.get('/learner-state/{cid}/history')
def state_history(cid:str,u=Depends(current_user)):
    with sf()() as db:
        st=student(db,u)
        rows=db.scalars(select(m.LearnerStateHistory).join(m.LearnerState).where(m.LearnerState.student_id==st.id,m.LearnerState.concept_id==cid).order_by(m.LearnerStateHistory.created_at.desc()).limit(200))
        return [row_dict(x) for x in rows]

@router.get('/evidence')
def evidence(u=Depends(current_user)):
    with sf()() as db:
        st=student(db,u)
        return [row_dict(x) for x in db.scalars(select(m.LearningEvidence).where(m.LearningEvidence.student_id==st.id).order_by(m.LearningEvidence.seq.desc()).limit(200))]

@router.get('/misconceptions')
def misconceptions(u=Depends(current_user)):
    with sf()() as db:
        st=student(db,u)
        return [row_dict(x) for x in db.scalars(select(m.LearnerMisconception).where(m.LearnerMisconception.student_id==st.id))]

@router.get('/graph')
def domain_graph(u=Depends(current_user)):
    with graph() as g:
        concepts=g.list_concepts('DSA')
        return {'concepts':[asdict(c) for c in concepts], 'edges':[asdict(x) for x in g.all_prerequisite_edges('DSA')],
                'misconceptions':[asdict(x) for c in concepts for x in g.misconceptions_for(c.id)]}

@router.get('/research/scenarios')
def scenarios(u=Depends(research_user)):
    with sf()() as db:
        return [fields(x,'id','scenario_id','split','assessment_mode') for x in db.scalars(select(m.Scenario).order_by(m.Scenario.split,m.Scenario.scenario_id))]

@router.get('/research/scenarios/{sid}')
def scenario(sid:uuid.UUID,u=Depends(research_user)):
    with sf()() as db:
        x=db.get(m.Scenario,sid)
        if not x: raise HTTPException(404,'Scenario not found')
        return row_dict(x)

@router.get('/research/experiments')
def runs(u=Depends(research_user)):
    with sf()() as db:
        return [fields(x,'id','name','status','created_at','cost_estimate','budget_usd','confirmed_at','stop_reason','cost_estimate_sha256') for x in db.scalars(select(m.ExperimentRun).order_by(m.ExperimentRun.created_at.desc()))]

@router.get('/research/experiments/{rid}')
def run_detail(rid:uuid.UUID,u=Depends(research_user)):
    with sf()() as db:
        r=db.get(m.ExperimentRun,rid)
        if not r: raise HTTPException(404,'Run not found')
        items=db.execute(select(m.ExperimentResponse,m.Scenario.scenario_id).join(m.Scenario,m.Scenario.id==m.ExperimentResponse.scenario_pk).where(m.ExperimentResponse.run_id==rid)).all()
        return {'run':row_dict(r),'items':[{**row_dict(i),'scenario_id':sid} for i,sid in items]}

@router.get('/research/experiments/{rid}/diagnostics')
def experiment_diagnostics(rid:uuid.UUID,u=Depends(research_user)):
    from .diagnostics import collect_replay
    with sf()() as db:
        run=db.get(m.ExperimentRun,rid)
        if not run: raise HTTPException(404,'Run not found')
        items=list(db.scalars(select(m.ExperimentResponse).where(m.ExperimentResponse.run_id==rid)))
        replays=list(db.scalars(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id==rid)))
        try:
            traces=[collect_replay(db,r,row_dict) for r in replays]
        except ValueError as exc:
            raise HTTPException(409,str(exc))
        return {'run_id':rid,'replays':traces,'items':[
            {'item':row_dict(i),'tutor_call':row_dict(t) if (t:=db.get(m.TutorRun,i.tutor_run_id)) is not None else None}
            for i in items], 'note':'Read-only diagnostic export; does not run or repeat any AI calls.'}


@router.post('/research/experiments',dependencies=[Depends(csrf)])
def plan(cfg:ExperimentConfig,u=Depends(research_user)):
    if cfg.split not in ('development','dev_variant'):
        raise HTTPException(409,'Held-out plans must use the original verified research checkout and signed manifest.')
    try:
        with graph() as g:
            svc=ExperimentService(sf(),g,lambda name:build_provider(name,get_settings()))
            rid=svc.plan(cfg)
        with sf()() as db:
            return row_dict(db.get(m.ExperimentRun,rid))
    except (ValueError,PermissionError) as exc:
        raise HTTPException(422,str(exc))

class Confirmation(BaseModel):
    estimate_sha256:str
    note:str=Field(min_length=1,max_length=500)

@router.post('/research/experiments/{rid}/confirm',dependencies=[Depends(csrf)])
def confirm(rid:uuid.UUID,body:Confirmation,u=Depends(research_user)):
    with sf()() as db:
        r=db.get(m.ExperimentRun,rid)
        if not r: raise HTTPException(404,'Run not found')
        if r.frozen_config['config']['split'] not in ('development','dev_variant'):
            raise HTTPException(409,'Held-out confirmation requires original research checkout')
    try:
        with graph() as g:
            ExperimentService(sf(),g,lambda name:build_provider(name,get_settings())).confirm(rid,body.estimate_sha256,body.note)
    except (ValueError,PermissionError) as exc:
        raise HTTPException(422,str(exc))
    return {'confirmed':True,'command':f'docker compose exec backend python -m app.cli experiment run --run {rid}'}

@router.get('/research/settings')
def settings(u=Depends(research_user)):
    s=get_settings()
    return {k:{'provider':s.resolve(c)[0].value,'model':s.resolve(c)[1], 'max_output_tokens':s.analyzer_max_output_tokens if c==Component.ANALYZER else s.tutor_max_output_tokens, 'temperature':s.analyzer_temperature if c==Component.ANALYZER else s.tutor_temperature} for k,c in [('analyzer',Component.ANALYZER),('tutor',Component.TUTOR),('summary',Component.SUMMARY),('direct_update',Component.DIRECT_UPDATE)]}

class Packet(BaseModel):
    scenario_ids:list[str]=Field(default_factory=list,max_length=100)
    reviewers:list[str]=Field(min_length=1,max_length=10)
    seed:int=20261209
    dataset_version_id:uuid.UUID|None=None

def safe_codes(codes):
    if len(set(codes))!=len(codes) or not all(re.fullmatch(r'[A-Za-z0-9_-]{1,40}',x) for x in codes):
        raise HTTPException(422,'Reviewer IDs must be unique simple codes (letters, digits, _ or -).')


def zipped(directory,filename):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        for p in sorted(directory.rglob('*')):
            if p.is_file(): z.write(p,p.relative_to(directory))
    buf.seek(0)
    return StreamingResponse(buf,media_type='application/zip',headers={'Content-Disposition':f'attachment; filename={filename}'})

@router.post('/research/annotations/packets',dependencies=[Depends(csrf)])
def annotation_packets(body:Packet,u=Depends(research_user)):
    from app.annotation import annotations as an
    safe_codes(body.reviewers)
    if not body.scenario_ids: raise HTTPException(422,'Select scenario IDs')
    with tempfile.TemporaryDirectory() as tmp, sf()() as db, graph() as g:
        try: an.export_packets(db,g,body.scenario_ids,body.reviewers,body.seed,Path(tmp),body.dataset_version_id)
        except ValueError as exc: raise HTTPException(422,str(exc))
        return zipped(Path(tmp),'annotation_packets.zip')

class AnnotationImport(BaseModel):
    csv_text:str=Field(max_length=2_000_000)
    source:Literal['HUMAN_INDEPENDENT','HUMAN_ADJUDICATED']
    dataset_version_id:uuid.UUID|None=None

@router.post('/research/annotations/import',dependencies=[Depends(csrf)])
def annotation_import(body:AnnotationImport,u=Depends(research_user)):
    from app.annotation import annotations as an
    with sf()() as db, graph() as g:
        try: n=an.import_sheet(db,g,body.csv_text,body.source,body.dataset_version_id); db.commit()
        except (ValueError,IntegrityError) as exc: db.rollback(); raise HTTPException(422,str(exc))
        return {'imported':n}

@router.post('/research/ratings/{rid}/packets',dependencies=[Depends(csrf)])
def rating_packets(rid:uuid.UUID,body:Packet,u=Depends(research_user)):
    from app.annotation import ratings as rt
    safe_codes(body.reviewers)
    with tempfile.TemporaryDirectory() as tmp, sf()() as db:
        if not db.get(m.ExperimentRun,rid): raise HTTPException(404,'Run not found')
        base=Path(tmp); rt.export_packets(db,rid,body.reviewers,body.seed,base/'reviewer_packets',base/'RESEARCHER_ONLY')
        return zipped(base,'rating_packets_RESEARCHER_ONLY.zip')

class RatingImport(BaseModel):
    csv_text:str=Field(max_length=2_000_000)
    key:dict

@router.post('/research/ratings/import',dependencies=[Depends(csrf)])
def rating_import(body:RatingImport,u=Depends(research_user)):
    from app.annotation import ratings as rt
    with sf()() as db:
        try: n=rt.import_ratings(db,body.csv_text,body.key); db.commit()
        except (ValueError,KeyError,IntegrityError) as exc: db.rollback(); raise HTTPException(422,str(exc))
        return {'imported':n}

@router.get('/research/experiments/{rid}/statistics')
def statistics(rid:uuid.UUID,u=Depends(research_user)):
    from app.analysis.stats import paired_permutation_test,bootstrap_ci,mean
    with sf()() as db:
        run=db.get(m.ExperimentRun,rid)
        if not run: raise HTTPException(404,'Run not found')
        rows=db.execute(select(m.ExperimentResponse,m.ResponseRating,m.Scenario.scenario_id).join(m.ResponseRating,m.ResponseRating.experiment_response_id==m.ExperimentResponse.id).join(m.Scenario,m.Scenario.id==m.ExperimentResponse.scenario_pk).where(m.ExperimentResponse.run_id==rid,m.ResponseRating.rater_kind=='HUMAN',m.ExperimentResponse.status=='COMPLETED')).all()
        scores=defaultdict(list)
        for item,r,sid in rows:
            if item.repetition==run.frozen_config.get('rated_repetition',{}).get(f'{sid}/{item.condition}'):
                scores[sid,item.condition].append((r.pedagogical_fit+r.personalization)/2)
        pairs=[(sid,mean(v),mean(scores[sid,'B2'])) for (sid,c),v in scores.items() if c=='B3' and len(v)>=2 and len(scores.get((sid,'B2'),[]))>=2]
        diffs=[a-b for _,a,b in pairs]
        return {'paired_n':len(diffs),'planned_scenarios':len(run.frozen_config['scenarios']),'human_rating_rows':len(rows), 'pairs':pairs,'mean_difference':mean(diffs) if diffs else None,'permutation':paired_permutation_test(diffs) if diffs else None,'bootstrap_ci':bootstrap_ci(diffs) if len(diffs)>1 else None,'note':'Only prespecified repetitions with at least two human ratings in both conditions are paired.'}

@router.get('/research/experiments/{rid}/job')
def job_status(rid:uuid.UUID,u=Depends(research_user)):
    from .job import ProductJob
    with sf()() as db:
        j=db.get(ProductJob,rid)
        return row_dict(j) if j else {'status':'NOT_QUEUED'}

@router.post('/research/experiments/{rid}/start',dependencies=[Depends(csrf)])
def start_job(rid:uuid.UUID,u=Depends(research_user)):
    from .job import ProductJob
    with sf()() as db:
        r=db.scalar(select(m.ExperimentRun).where(m.ExperimentRun.id==rid).with_for_update())
        if not r: raise HTTPException(404,'Run not found')
        if r.frozen_config['config']['split'] not in ('development','dev_variant'):
            raise HTTPException(409,'Held-out runs must execute on verified original research checkout')
        if r.status=='COMPLETED': raise HTTPException(409,'Run already completed')
        if not r.cost_estimate or not r.cost_estimate.get('complete') or r.confirmed_estimate_sha256!=r.cost_estimate_sha256:
            raise HTTPException(409,'Confirm a complete cost estimate first')
        j=db.get(ProductJob,rid)
        if j and j.status in ('RUNNING','QUEUED','CANCEL_REQUESTED'): raise HTTPException(409,'Already scheduled')
        if not j: j=ProductJob(run_id=rid,status='QUEUED'); db.add(j)
        else: j.status='QUEUED'; j.error=None
        db.commit(); return row_dict(j)

@router.post('/research/experiments/{rid}/cancel',dependencies=[Depends(csrf)])
def cancel_job(rid:uuid.UUID,u=Depends(research_user)):
    from .job import ProductJob
    with sf()() as db:
        j=db.scalar(select(ProductJob).where(ProductJob.run_id==rid).with_for_update())
        if not j or j.status not in ('QUEUED','RUNNING'): raise HTTPException(409,'No active job')
        j.status='CANCEL_REQUESTED' if j.status=='RUNNING' else 'CANCELLED'; j.error='Cancelled by researcher; in-flight item may finish.'; db.commit(); return row_dict(j)
