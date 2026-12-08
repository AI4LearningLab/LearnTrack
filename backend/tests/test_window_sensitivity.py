"""Window sensitivity from stored evidence. References here are TEST FIXTURES, not labels of any kind."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.analysis import window_sensitivity as ws


def ev(cid, t, opp):
    return {"concept_id": cid, "evidence_type": t, "eligible": True, "opportunity_id": opp, "evidence_id": opp,
            "misconception_events": []}


def scenario(sid, split="development"):
    seq = ["P", "N", "N", "N"]
    return ws.ScenarioEvidence(sid, split, [ws.TurnEvents(f"t{i}", [ev("D10", s, f"o{i}")]) for i, s in enumerate(seq)])


def test_states_per_turn_follow_each_registered_table():
    s = scenario("X")
    get = lambda v: [t["concepts"]["D10"] for t in ws.states_per_turn(s.turns, v)]
    assert get("v1") == ["DEVELOPING", "DEVELOPING", "NEEDS_SUPPORT", "NEEDS_SUPPORT"]
    assert get("v1-w1") == ["DEVELOPING", "NEEDS_SUPPORT", "NEEDS_SUPPORT", "NEEDS_SUPPORT"]
    assert get("v1-w3") == ["DEVELOPING", "DEVELOPING", "DEVELOPING", "NEEDS_SUPPORT"]


def test_accuracy_counts_missing_concepts_as_unknown():
    pred = [{"turn": "t0", "concepts": {"D10": "DEVELOPING", "D11": "NEEDS_SUPPORT"}}]
    assert ws.scenario_mastery_accuracy(pred, {"t0": {"D10": "DEVELOPING"}}) == (1, 2)
    assert ws.scenario_mastery_accuracy(pred, {"t0": {"D10": "DEVELOPING", "D12": "UNKNOWN"}}) == (2, 3)


def fixture_reference(version):
    s = scenario("X")
    return {t["turn"]: {"D10": t["concepts"]["D10"]} for t in ws.states_per_turn(s.turns, version)}


def test_d021_selects_alternative_only_when_ci_excludes_zero():
    scen = [scenario(f"D{i:02d}") for i in range(6)]
    refs = {s.scenario_id: fixture_reference("v1-w1") for s in scen}
    out = ws.compare_versions(scen, refs, "LLM_ASSISTED_PILOT", n_resamples_boot=2000)
    assert out["labels"][0].startswith("EXPLORATORY") and "pilot" in out["labels"][1]
    c = out["comparisons"]["v1-w1"]
    assert c["n"] == 6 and c["mean_diff_vs_baseline"] == pytest.approx(0.25) and c["ci95"][0] > 0
    assert c["p_two_sided"] == pytest.approx(2 / 64)
    assert out["d021_selected"] == "v1-w1"


def test_d021_keeps_baseline_when_it_is_best_or_tied():
    scen = [scenario(f"D{i:02d}") for i in range(4)]
    out = ws.compare_versions(scen, {s.scenario_id: fixture_reference("v1") for s in scen}, "HUMAN_ADJUDICATED",
                              n_resamples_boot=500)
    assert out["d021_selected"] == "v1" and out["labels"] == [ws.EXPLORATORY]
    assert all(c["mean_diff_vs_baseline"] < 0 for c in out["comparisons"].values())


def test_scenarios_without_reference_are_listed_not_scored():
    out = ws.compare_versions([scenario("A"), scenario("B")], {"A": fixture_reference("v1")}, "HUMAN_ADJUDICATED",
                              n_resamples_boot=200)
    assert out["scenarios"] == ["A"] and out["scenarios_without_reference"] == ["B"]


@pytest.mark.parametrize("split", ["evaluation", "challenge", "long_history"])
def test_heldout_splits_are_refused(split):
    with pytest.raises(ws.SplitNotAllowed):
        ws.compare_versions([scenario("E01", split)], {"E01": fixture_reference("v1")}, "HUMAN_ADJUDICATED")


def test_bad_reference_source_refused():
    with pytest.raises(ValueError):
        ws.compare_versions([scenario("A")], {}, "HUMAN_INDEPENDENT")


# ------------------------------------------------------------------ stored replay (mock provider, no network)
@pytest.mark.postgres
def test_load_replay_evidence_from_a_mock_run(env_runner):
    from tests.test_experiment_runner import cfg, service

    svc, prov = service(env_runner)
    run_id = svc.plan(cfg(conditions=["A2"], repetitions=1, scenario_ids=["D02"]))
    asyncio.run(svc.execute(run_id))
    calls_before = len(prov.kinds)
    with Session(env_runner[0]) as db:
        rp = db.scalar(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id))
        se = ws.load_replay_evidence(db, rp.id)
        sc = db.get(m.Scenario, rp.scenario_pk)
        assert [t.turn for t in se.turns] == [t["id"] for t in sc.history if t["role"] == "student"]
        assert all(len(t.events) == 1 and t.events[0]["concept_id"] == "D10" for t in se.turns)
        # Re-applying the stored events under v1 reproduces the states the replay recorded.
        recorded = [ts["state"]["concepts"].get("D10", {}).get("mastery") for ts in rp.trace["turn_states"]]
        assert [t["concepts"]["D10"] for t in ws.states_per_turn(se.turns, "v1")] == recorded
        # Held-out scenarios are refused at load time too.
        sc.split = "evaluation"
        db.flush()
        with pytest.raises(ws.SplitNotAllowed):
            ws.load_replay_evidence(db, rp.id)
        db.rollback()
    assert len(prov.kinds) == calls_before   # loading and re-replaying made no provider call


@pytest.fixture
def env_runner(migrated_db, loaded):
    from app.datasets.importer import import_pack
    from app.graph.memory import InMemoryGraphRepository

    engine, _ = migrated_db
    with Session(engine) as s:
        import_pack(s, loaded)
        s.commit()
    g = InMemoryGraphRepository()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    return engine, g
