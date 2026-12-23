"""Experiment runner against real PostgreSQL with test-only providers (no network, no paid calls).

Scenarios used: development split only. All outputs are mechanical mock outputs.
"""
from __future__ import annotations

import asyncio
import copy
import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import models as m
from app.datasets.importer import import_pack
from app.experiments import cost as cost_mod
from app.experiments.config import ExperimentConfig, HeldoutLocked, ModelSpec, rated_repetition
from app.experiments.runner import ExperimentService, GateRefused
from app.graph.memory import InMemoryGraphRepository
from app.providers import pricing
from app.providers.exceptions import InvalidModel, ProviderUnavailable, RateLimited
from tests.support.routing_mock import CrashError, RoutingMock

pytestmark = pytest.mark.postgres
SPEC = ModelSpec(provider="mock", model="mock-model", max_output_tokens=500)
ALL = ["A1", "A1b", "A2", "B1", "B2", "B3", "B4", "B5"]


def cfg(**kw) -> ExperimentConfig:
    base = dict(name="t", split="development", scenario_ids=["D02", "D03"], conditions=ALL, repetitions=2,
                analyzer=SPEC, tutor=SPEC, summary=SPEC, direct_update=SPEC)
    base.update(kw)
    return ExperimentConfig(**base)


@pytest.fixture
def env(migrated_db, loaded):
    engine, _ = migrated_db
    with Session(engine) as s:
        import_pack(s, loaded)
        s.commit()
    g = InMemoryGraphRepository()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    return engine, g


def service(env, provider: RoutingMock | None = None, providers: dict | None = None):
    engine, g = env
    provider = provider or RoutingMock(max_retries=0)
    providers = providers or {}
    return ExperimentService(sessionmaker(engine), g, lambda name: providers.get(name, provider)), provider


def count(engine, model, *where):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


# ------------------------------------------------------------------ plan / freeze
def test_plan_freezes_config_prompts_scenarios_and_enqueues(env):
    svc, _ = service(env)
    run_id = svc.plan(cfg())
    with Session(env[0]) as db:
        run = db.get(m.ExperimentRun, run_id)
        fz = run.frozen_config
        assert run.status == "QUEUED" and len(run.config_sha256) == 64
        assert [s["scenario_id"] for s in fz["scenarios"]] == ["D02", "D03"]
        ids = {p["prompt_id"] for p in fz["prompts"]}
        assert {"evidence_analyzer", "common_tutor", "history_summary", "direct_state_update",
                "direct_state_update_rules", "strategy_fade_support"} <= ids
        assert fz["versions"] == {"policy": "v1", "reasoner": "reasoner-v1", "strategy": "strategy-v1",
                                  "composer": "composer-v1", "pipeline_revision": "rc2"}
        assert fz["dataset"]["is_synthetic"] is True
        assert fz["rated_repetition"]["D02/B3"] == rated_repetition(20261209, "D02", "B3", 2)
        assert all(1 <= v <= 2 for v in fz["rated_repetition"].values())
        assert not any(k.endswith("/A1") for k in fz["rated_repetition"])
        est = run.cost_estimate
        assert est["paid"] is False and est["complete"] and est["total_upper_usd"] == 0.0
    assert count(env[0], m.ExperimentResponse, m.ExperimentResponse.run_id == run_id) == 2 * len(ALL) * 2
    assert count(env[0], m.TutorRun) == 0   # planning makes no LLM calls


@pytest.mark.parametrize("split", ["evaluation", "challenge"])
def test_heldout_splits_are_locked(env, split):
    svc, _ = service(env)
    with pytest.raises(HeldoutLocked):
        svc.plan(cfg(split=split, scenario_ids=None, heldout_manifest_sha256="0" * 64))


def test_plan_rejects_missing_model_specs_and_unknown_scenarios(env):
    svc, _ = service(env)
    with pytest.raises(ValueError, match="summary"):
        svc.plan(cfg(summary=None))
    with pytest.raises(ValueError, match="unknown scenario"):
        svc.plan(cfg(scenario_ids=["E01"]))


def test_a3_refused_without_adjudicated_human_evidence(env):
    svc, _ = service(env)
    with pytest.raises(ValueError, match="adjudicated human evidence"):
        svc.plan(cfg(conditions=["A3"]))


def test_default_repetitions_is_three():
    assert ExperimentConfig(name="x", split="development", conditions=["B1"], tutor=SPEC).repetitions == 3


# ------------------------------------------------------------------ full run
def test_full_run_all_conditions_isolated_and_shared_replay(env):
    engine, _ = env
    with Session(engine) as db:   # a real (non-experimental) student that must stay untouched
        u = m.User(email="real@example.invalid", password_hash="x", role="STUDENT")
        db.add(u)
        db.flush()
        real = m.Student(pseudonym="REAL-1", user_id=u.id)
        db.add(real)
        db.commit()
        real_id = real.id
    svc, prov = service(env)
    run_id = svc.plan(cfg())
    st = asyncio.run(svc.execute(run_id))
    assert st["status"] == "COMPLETED" and st["items"] == {"COMPLETED": 32}
    # one shared replay per (scenario, repetition), each on its own experimental learner
    assert count(engine, m.ExperimentReplay, m.ExperimentReplay.run_id == run_id) == 4
    with Session(engine) as db:
        reps = db.scalars(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id)).all()
        learners = {r.student_id for r in reps}
        assert len(learners) == 4
        assert all(db.get(m.Student, sid).is_experimental and db.get(m.Student, sid).user_id is None for sid in learners)
        assert all(len(r.trace["turn_states"]) == 3 and r.final_query["targets"] == ["DSA:D10"] for r in reps)
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence).where(
            m.LearningEvidence.student_id == real_id)) == 0
        # B3 and B5 for the same scenario/repetition point at the same replay
        items = db.scalars(select(m.ExperimentResponse).where(m.ExperimentResponse.run_id == run_id)).all()
        by = {(i.scenario_pk, i.repetition, i.condition): i for i in items}
        for (spk, rep, c), i in by.items():
            if c == "B3":
                assert i.output["replay_id"] == by[(spk, rep, "B5")].output["replay_id"] == by[(spk, rep, "A2")].output["replay_id"]
                assert "strategy" not in i.output and "strategy" in by[(spk, rep, "B5")].output
            if c == "B4":
                assert i.output["summary"] == "mock summary of the conversation"
            if c in ("A1", "A1b"):
                assert len(i.output["turn_states"]) == 3 and "unknown_concept:ZZ9" in sum(i.output["id_problems"].values(), [])
            if c.startswith("B"):
                tr = db.get(m.TutorRun, i.tutor_run_id)
                assert tr.composed_messages["condition"] == c and tr.experiment_run_id == run_id
    # call accounting: per scenario-rep: 3 history analyses + 1 final; 5 tutor; 1 summary; 2x3 direct updates
    assert prov.kinds.count("analyzer") == 4 * 4 and prov.kinds.count("tutor") == 4 * 5
    assert prov.kinds.count("summary") == 4 and prov.kinds.count("direct_update") == 4 * 6
    assert st["llm_calls"] == len(prov.kinds)


def test_final_query_never_committed_in_runs(env):
    engine, _ = env
    svc, _ = service(env)
    run_id = svc.plan(cfg(conditions=["B3"], repetitions=1, scenario_ids=["D02"]))
    asyncio.run(svc.execute(run_id))
    with Session(engine) as db:
        rp = db.scalar(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id))
        final = db.get(m.Scenario, rp.scenario_pk).final["content"]
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence).where(
            m.LearningEvidence.student_id == rp.student_id)) == 3
        assert db.scalar(select(func.count()).select_from(m.LearningEvidence).where(
            m.LearningEvidence.source_quote == final)) == 0
        assert rp.final_query["observations"][0]["source_quote"] == final   # kept for separate evaluation


# ------------------------------------------------------------------ crash / resume / failures
def test_crash_mid_run_then_resume_completes_without_duplicates(env):
    engine, _ = env

    def crash(kind, n, req):
        if n == 9:
            raise CrashError("worker killed")

    prov = RoutingMock(fail=crash, max_retries=0)
    svc, _ = service(env, prov)
    run_id = svc.plan(cfg(conditions=["A2", "B1", "B3", "B5"], repetitions=2))
    with pytest.raises(CrashError):
        asyncio.run(svc.execute(run_id))
    with Session(engine) as db:
        statuses = db.scalars(select(m.ExperimentResponse.status).where(m.ExperimentResponse.run_id == run_id)).all()
        assert "RUNNING" in statuses and "COMPLETED" in statuses
    prov.fail = None
    st = asyncio.run(svc.execute(run_id))
    assert st["status"] == "COMPLETED" and st["items"] == {"COMPLETED": 16}
    assert count(engine, m.ExperimentReplay, m.ExperimentReplay.run_id == run_id) == 4
    assert count(engine, m.TutorRun, m.TutorRun.experiment_run_id == run_id, m.TutorRun.purpose == "TUTOR") == 12
    with Session(engine) as db:
        for rp in db.scalars(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id)):
            assert db.scalar(select(func.count()).select_from(m.LearningEvidence).where(
                m.LearningEvidence.student_id == rp.student_id)) == 3


def test_failed_items_are_recorded_retried_and_capped(env):
    def fail_b2(kind, n, req):
        if kind == "tutor" and "EARLIER CONVERSATION" in req.messages[0].content:
            raise ProviderUnavailable("503", provider="mock", status_code=503)

    prov = RoutingMock(fail=fail_b2, max_retries=0)
    svc, _ = service(env, prov)
    run_id = svc.plan(cfg(conditions=["B1", "B2"], repetitions=1, scenario_ids=["D02"]))
    st = asyncio.run(svc.execute(run_id))
    assert st["status"] == "PARTIALLY_COMPLETED" and st["items"] == {"COMPLETED": 1, "FAILED": 1}
    for _ in range(3):
        asyncio.run(svc.execute(run_id))
    with Session(env[0]) as db:
        item = db.scalar(select(m.ExperimentResponse).where(m.ExperimentResponse.condition == "B2"))
        assert item.status == "FAILED" and item.attempts == 3 and "ProviderUnavailable" in item.error
        assert item.tutor_run_id is None and item.output is None   # no output claimed
        errs = db.scalars(select(m.TutorRun.error).where(m.TutorRun.purpose == "TUTOR", m.TutorRun.error.is_not(None))).all()
        assert len(errs) == 3 and all("ProviderUnavailable" in e for e in errs)   # every failed call audited
    prov.fail = None
    assert asyncio.run(svc.execute(run_id))["items"] == {"COMPLETED": 1, "FAILED": 1}   # cap respected


def test_items_whose_every_turn_failed_are_failed_not_completed(env):
    """D-069: A1/A1b/A2 (and B3/B5 via the shared replay) must not be COMPLETED when every call failed."""
    def fail_state(kind, n, req):
        if kind != "tutor" and kind != "summary":
            raise InvalidModel("404 not available", provider="mock", status_code=404)

    prov = RoutingMock(fail=fail_state, max_retries=0)
    svc, _ = service(env, prov)
    run_id = svc.plan(cfg(conditions=["A1", "A2", "B3", "B1"], repetitions=1, scenario_ids=["D02"]))
    st = asyncio.run(svc.execute(run_id))
    assert st["items"] == {"COMPLETED": 1, "FAILED": 3}
    with Session(env[0]) as db:
        items = {i.condition: i for i in db.scalars(select(m.ExperimentResponse))}
        assert "all" in items["A1"].error and items["A1"].output is None
        assert "replay failed" in items["A2"].error and "replay failed" in items["B3"].error
        rep = db.scalar(select(m.ExperimentReplay))
        assert rep.status == "FAILED" and rep.trace is not None   # kept for audit, never reused
    prov.fail = None
    st = asyncio.run(svc.execute(run_id))   # resume retries with a fresh replay
    assert st["items"] == {"COMPLETED": 4}
    with Session(env[0]) as db:
        assert db.scalar(select(m.ExperimentReplay)).status == "COMPLETED"


def test_transport_errors_fail_the_item_and_are_retried(env):
    """D-070: one quota error on one turn must not be stored as a model failure inside a COMPLETED item."""
    hits = {"direct_update": 0, "analyzer": 0}

    def quota_once(kind, n, req):
        if kind in hits and hits[kind] == 1:   # the second call of each kind hits a 429
            hits[kind] += 1
            raise RateLimited("429", provider="mock", status_code=429)
        if kind in hits:
            hits[kind] += 1

    prov = RoutingMock(fail=quota_once, max_retries=0)
    svc, _ = service(env, prov)
    run_id = svc.plan(cfg(conditions=["A1", "A2", "B3"], repetitions=1, scenario_ids=["D02"]))
    st = asyncio.run(svc.execute(run_id))
    assert st["items"].get("FAILED", 0) >= 2
    with Session(env[0]) as db:
        items = {i.condition: i for i in db.scalars(select(m.ExperimentResponse))}
        assert "transport error" in items["A1"].error and items["A1"].output is None
        assert "transport errors" in items["A2"].error
        rep = db.scalar(select(m.ExperimentReplay))
        # B3 re-ran the failed replay with a fresh learner in the same pass; a reused replay is never transport-tainted
        assert rep.status == "FAILED" or rep.trace["transport_failed_turns"] == []
        assert db.scalar(select(func.count()).select_from(m.TutorRun).where(m.TutorRun.error.like("%429%"))) == 2
    prov.fail = None
    st = asyncio.run(svc.execute(run_id))
    assert st["items"] == {"COMPLETED": 3}
    with Session(env[0]) as db:
        for i in db.scalars(select(m.ExperimentResponse).where(m.ExperimentResponse.condition.in_(["A1", "A2"]))):
            assert i.output["failed_turns"] == []


# ------------------------------------------------------------------ paid gate, budget, drift, lock
@pytest.fixture
def priced(monkeypatch):
    monkeypatch.setitem(pricing.PRICES, ("paidmock", "pm-1"), pricing.Price(1.0, 2.0, None, "TEST PRICE", "test"))
    return ModelSpec(provider="paidmock", model="pm-1", max_output_tokens=500)


def test_paid_run_refused_until_exact_estimate_confirmed(env, priced):
    prov = RoutingMock(name="paidmock", max_retries=0)
    svc, _ = service(env, prov)
    run_id = svc.plan(cfg(conditions=["B1"], repetitions=1, scenario_ids=["D02"], tutor=priced))
    with Session(env[0]) as db:
        run = db.get(m.ExperimentRun, run_id)
        est, est_sha = run.cost_estimate, run.cost_estimate_sha256
    assert est["paid"] and est["complete"] and est["total_upper_usd"] > 0
    with pytest.raises(GateRefused, match="not confirmed"):
        asyncio.run(svc.execute(run_id))
    assert prov.kinds == []
    with pytest.raises(GateRefused, match="does not match"):
        svc.confirm(run_id, "f" * 64, "wrong")
    svc.confirm(run_id, est_sha, "researcher approved in test")
    st = asyncio.run(svc.execute(run_id))
    with Session(env[0]) as db:
        err = db.scalar(select(m.ExperimentResponse.error))
    assert st["status"] == "COMPLETED" and prov.kinds == ["tutor"], (st, err)


def test_unpriced_paid_model_cannot_be_confirmed(env):
    svc, _ = service(env, RoutingMock(name="paidmock"))
    run_id = svc.plan(cfg(conditions=["B1"], repetitions=1, scenario_ids=["D02"],
                          tutor=ModelSpec(provider="paidmock", model="unpriced", max_output_tokens=10)))
    with Session(env[0]) as db:
        run = db.get(m.ExperimentRun, run_id)
        assert run.cost_estimate["complete"] is False and run.cost_estimate["total_upper_usd"] is None
        sha = run.cost_estimate_sha256
    with pytest.raises(GateRefused, match="incomplete"):
        svc.confirm(run_id, sha, "x")


def test_estimate_arithmetic(env, priced):
    svc, _ = service(env, RoutingMock(name="paidmock"))
    run_id = svc.plan(cfg(conditions=["B1", "B2"], repetitions=3, scenario_ids=["D02", "D03"], tutor=priced))
    with Session(env[0]) as db:
        c = db.get(m.ExperimentRun, run_id).cost_estimate["components"]["tutor"]
    assert c["calls"] == 2 * 2 * 3 and c["output_tokens_upper"] == 12 * 500
    assert c["cost_upper_usd"] == round((c["input_tokens"] * 1.0 + 12 * 500 * 2.0) / 1e6, 4)
    assert c["output_tokens_expected"] == 12 * 500   # expected capped by max_output_tokens (600 > 500)


def test_spend_cap_stops_run(env, priced):
    prov = RoutingMock(name="paidmock", usage=(400_000, 400_000), max_retries=0)   # far above the estimate
    svc, _ = service(env, prov)
    run_id = svc.plan(cfg(conditions=["B1"], repetitions=3, scenario_ids=["D02", "D03"], tutor=priced))
    with Session(env[0]) as db:
        svc.confirm(run_id, db.get(m.ExperimentRun, run_id).cost_estimate_sha256, "test")
    st = asyncio.run(svc.execute(run_id))
    assert st["status"] == "PARTIALLY_COMPLETED" and "spend cap reached" in st["stop_reason"]
    assert st["items"]["COMPLETED"] == 1 and st["items"]["QUEUED"] == 5


def test_prompt_drift_blocks_execution(env):
    svc, _ = service(env)
    run_id = svc.plan(cfg(conditions=["B1"], repetitions=1, scenario_ids=["D02"]))
    with Session(env[0]) as db:
        run = db.get(m.ExperimentRun, run_id)
        fz = copy.deepcopy(run.frozen_config)
        fz["prompts"][0]["sha256"] = "0" * 64
        run.frozen_config = fz
        db.commit()
    with pytest.raises(GateRefused, match="prompt files changed"):
        asyncio.run(svc.execute(run_id))


def test_second_worker_refused(env):
    engine, _ = env
    svc, _ = service(env)
    run_id = svc.plan(cfg(conditions=["B1"], repetitions=1, scenario_ids=["D02"]))
    key = int.from_bytes(run_id.bytes[:8], "big", signed=True)
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": key})
        with pytest.raises(GateRefused, match="another worker"):
            asyncio.run(svc.execute(run_id))
        conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})


def test_completed_run_is_not_rerun(env):
    svc, prov = service(env)
    run_id = svc.plan(cfg(conditions=["B1"], repetitions=1, scenario_ids=["D02"]))
    asyncio.run(svc.execute(run_id))
    n = len(prov.kinds)
    assert asyncio.run(svc.execute(run_id))["status"] == "COMPLETED" and len(prov.kinds) == n


# ------------------------------------------------------------------ A3
def test_a3_uses_adjudicated_evidence_through_same_policy(env):
    """The annotation rows below are SOFTWARE TEST FIXTURES in a throwaway test database, not labels."""
    engine, _ = env
    with Session(engine) as db:
        sc = db.scalar(select(m.Scenario).where(m.Scenario.scenario_id == "D02"))
        for t in [t for t in sc.history if t["role"] == "student"][:2]:
            db.add(m.HumanAnnotation(scenario_pk=sc.id, message_ref=t["id"], label_source="HUMAN_ADJUDICATED",
                                     status="SUBMITTED", payload={"note": "TEST FIXTURE", "observations": [{
                                         "concept_id": "D12", "correctness": "CORRECT", "evidence_type": "P",
                                         "assistance": "NONE_OBSERVED", "task_difficulty": "BASIC",
                                         "attribution": "STUDENT_OWN", "source_quote": t["content"], "reason": "fixture",
                                         "misconception_events": [], "eligible": True}]}))
        db.commit()
    svc, prov = service(env)
    run_id = svc.plan(cfg(conditions=["A3"], repetitions=1, scenario_ids=["D02"]))
    st = asyncio.run(svc.execute(run_id))
    assert st["status"] == "COMPLETED" and prov.kinds == []   # A3 makes no LLM calls
    with Session(engine) as db:
        out = db.scalar(select(m.ExperimentResponse.output).where(m.ExperimentResponse.run_id == run_id))
    states = [s["state"]["concepts"].get("D12", {}).get("mastery") for s in out["turn_states"]]
    assert states == ["DEVELOPING", "CONFIDENT", "CONFIDENT"]


def test_estimator_flags_gemini_upper_bound(env):
    engine, g = env
    spec = ModelSpec(provider="gemini", model="gemini-3.6-flash", max_output_tokens=1000)
    c = cfg(conditions=["B1"], repetitions=1, scenario_ids=["D02"], tutor=spec)
    with Session(engine) as db:
        from app.experiments.config import freeze
        fz, _, _ = freeze(db, c)
        sc = db.scalar(select(m.Scenario).where(m.Scenario.scenario_id == "D02"))
    est, _ = cost_mod.estimate(c, fz, [{"scenario_id": "D02", "history": sc.history, "final": sc.final,
                                        "assessment_mode": sc.assessment_mode}], g)
    assert est["paid"] and any("Gemini" in f for f in est["flags"])
