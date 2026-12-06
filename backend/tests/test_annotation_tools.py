"""Stage 6/7 annotation, adjudication, pilot-annotator and blinded-rating tools.

Everything here runs on real PostgreSQL with TEST-ONLY providers (no network, no paid calls).
All sheets below are SOFTWARE FIXTURES written by the test: they are not labels or ratings of anything.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.analysis import window_sensitivity as ws
from app.annotation import annotations as an
from app.annotation import pilot as pl
from app.annotation import ratings as rt
from app.providers.base import RawOutcome
from app.providers.types import FinishReason, TokenUsage
from tests.support.routing_mock import RoutingMock
from tests.test_experiment_runner import cfg, service

pytestmark = pytest.mark.postgres
SC = ["D02", "D03"]


@pytest.fixture
def env(migrated_db, loaded):
    from app.datasets.importer import import_pack
    from app.graph.memory import InMemoryGraphRepository

    engine, _ = migrated_db
    with Session(engine) as s:
        import_pack(s, loaded)
        s.commit()
    g = InMemoryGraphRepository()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    return engine, g


def blank(rev, sid, mid, kind):
    return {**{c: "" for c in an.COLUMNS}, "reviewer_id": rev, "scenario_id": sid, "message_id": mid, "turn_kind": kind}


def fixture_sheet(rev, evidence_type, mastery, signal=True):
    """Every D02/D03 student message gets a placeholder row; D02-U1 gets an observation and state."""
    rows = []
    for sid, n in (("D02", 3), ("D03", 3)):
        for i in range(1, n + 1):
            rows.append(blank(rev, sid, f"{sid}-U{i}", "history"))
        rows.append(blank(rev, sid, f"{sid}-F", "final"))
    rows[0].update(concept_id="D10", evidence_type=evidence_type, correctness="INCORRECT", assistance="NONE_OBSERVED",
                   difficulty="BASIC", attribution="STUDENT_OWN", source_quote="removes the most recent item",
                   eligible="Y" if evidence_type in "PN" else "N", rationale="fixture",
                   judged_mastery_after=mastery, judged_sufficiency_after="LIMITED", judged_conflict_after="N")
    if signal:
        rows.insert(1, {**blank(rev, "D02", "D02-U1", "history"), "concept_id": "D10", "misconception_id": "M_D10",
                        "signal": "ENDORSE", "judged_misconception_status_after": "CANDIDATE"})
    return an.write_csv(rows, an.COLUMNS)


# ------------------------------------------------------------------ packets
def test_reviewer_packets_are_dialogue_only_and_shuffled_per_reviewer(env, tmp_path):
    engine, g = env
    ids = ["D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08"]
    with Session(engine) as db:
        man = an.export_packets(db, g, ids, ["R1", "R2"], seed=7, out_dir=tmp_path)
        meta = list(db.scalars(select(m.ScenarioMetadata)))
        n_student = sum(len(an.student_messages(s)) for s in db.scalars(select(m.Scenario).where(m.Scenario.scenario_id.in_(ids))))
    assert sorted(man["scenario_order"]["R1"]) == ids and man["scenario_order"]["R1"] != man["scenario_order"]["R2"]
    with Session(engine) as db:   # deterministic for a fixed seed
        assert an.export_packets(db, g, ids, ["R1"], seed=7, out_dir=tmp_path / "again")["scenario_order"]["R1"] == \
            man["scenario_order"]["R1"]
    for rev in ("R1", "R2"):
        text = (tmp_path / f"dialogues_{rev}.md").read_text(encoding="utf-8") + (tmp_path / f"annotation_{rev}.csv").read_text(encoding="utf-8")
        for md in meta:   # no hidden design metadata leaks into a packet
            assert md.provenance not in text and f"category: {md.category}" not in text
        rows = list(csv.DictReader(io.StringIO((tmp_path / f"annotation_{rev}.csv").read_text(encoding="utf-8"))))
        assert len(rows) == n_student and list(rows[0]) == an.COLUMNS
        assert [r["scenario_id"] for r in rows if r["turn_kind"] == "final"] == man["scenario_order"][rev]
    assert "synthetic" in (tmp_path / "dialogues_R1.md").read_text(encoding="utf-8").lower()


# ------------------------------------------------------------------ import / validation
def test_import_validates_and_refuses_bad_rows(env):
    engine, g = env
    bad = fixture_sheet("R1", "N", "NEEDS_SUPPORT").replace("removes the most recent item", "not in the message")
    with Session(engine) as db:
        with pytest.raises(an.AnnotationError, match="source_quote"):
            an.import_sheet(db, g, bad, "HUMAN_INDEPENDENT")
        with pytest.raises(an.AnnotationError, match="signals must be"):
            an.import_sheet(db, g, fixture_sheet("R1", "V", "UNKNOWN"), "HUMAN_INDEPENDENT")
        with pytest.raises(an.AnnotationError, match="unknown concept"):
            an.import_sheet(db, g, fixture_sheet("R1", "N", "NEEDS_SUPPORT").replace("D10,", "ZZ9,"), "HUMAN_INDEPENDENT")
        final_state = fixture_sheet("R1", "N", "NEEDS_SUPPORT", signal=False).replace(
            "R1,D02,D02-F,final,,,,,,,,,,,,,,,,", "R1,D02,D02-F,final,D10,,,,,,,,,,,,DEVELOPING,LIMITED,N,")
        with pytest.raises(an.AnnotationError, match="final-query rows carry no judged state"):
            an.import_sheet(db, g, final_state, "HUMAN_INDEPENDENT")
        with pytest.raises(ValueError, match="pilot labels use"):
            an.import_sheet(db, g, fixture_sheet("R1", "N", "NEEDS_SUPPORT"), "LLM_ASSISTED_PILOT")
        assert db.scalar(select(func.count()).select_from(m.HumanAnnotation)) == 0


def test_payload_rows_round_trip(env):
    engine, g = env
    with Session(engine) as db:
        scen = an._scenarios(db, SC)
        parsed = an.parse_sheet(fixture_sheet("R1", "N", "NEEDS_SUPPORT"), an.catalogue(g), an._message_index(scen))
    mis = {mid: c for c, ms in an.catalogue(g).items() for mid in ms}
    rows = [r for (rev, sid, mid), p in parsed.items() for r in an.payload_rows(rev, sid, mid, p, mis)]
    with Session(engine) as db:
        again = an.parse_sheet(an.write_csv(rows, an.COLUMNS), an.catalogue(g), an._message_index(an._scenarios(db, SC)))
    assert again == parsed
    p = parsed[("R1", "D02", "D02-U1")]
    assert p["observations"][0]["misconception_events"] == [{"misconception_id": "M_D10", "signal": "ENDORSE"}]
    assert p["judged_states"] == {"D10": {"mastery": "NEEDS_SUPPORT", "evidence_sufficiency": "LIMITED", "conflict": False}}
    assert parsed[("R1", "D02", "D02-F")]["turn_kind"] == "final"


# ------------------------------------------------------------------ agreement -> adjudication -> A3
def test_agreement_adjudication_and_a3_end_to_end(env):
    engine, g = env
    with Session(engine) as db:
        assert an.import_sheet(db, g, fixture_sheet("R1", "N", "NEEDS_SUPPORT"), "HUMAN_INDEPENDENT") == 8
        an.import_sheet(db, g, fixture_sheet("R2", "V", "UNKNOWN", signal=False), "HUMAN_INDEPENDENT")
        db.commit()
        with pytest.raises(ValueError, match="already exist"):
            an.import_sheet(db, g, fixture_sheet("R1", "N", "NEEDS_SUPPORT"), "HUMAN_INDEPENDENT")
        db.rollback()
        ag = an.agreement(db, SC)
        assert ag["label"] == "human labels, before adjudication" and ag["messages"] == 8
        assert ag["evidence_type"]["n"] == 1 and ag["evidence_type"]["percent_agreement"] == 0.0
        assert ag["mastery"]["n"] == 1 and ag["misconception_status"]["n"] == 1
        sheet, unresolved = an.adjudication_sheet(db, g, SC, ("R1", "R2"))
    assert unresolved == 2
    rows = list(csv.DictReader(io.StringIO(sheet)))
    un = [r for r in rows if r["adjudication_status"] == "UNRESOLVED"]
    assert all("R1=" in r["adjudication_note"] and "R2=" in r["adjudication_note"] for r in un)
    with Session(engine) as db:
        with pytest.raises(an.AnnotationError, match="adjudication_status"):
            an.import_sheet(db, g, sheet, "HUMAN_ADJUDICATED")
    # The adjudicator resolves each blank (here: in R1's favour) and marks the rows RESOLVED.
    r1 = {(r["message_id"], r["concept_id"], r["misconception_id"]): r
          for r in csv.DictReader(io.StringIO(fixture_sheet("R1", "N", "NEEDS_SUPPORT")))}
    for r in un:
        src = r1[(r["message_id"], r["concept_id"], r["misconception_id"])]
        for c in an.COLUMNS[4:]:
            r[c] = r[c] or src[c]
        r["adjudication_status"] = "RESOLVED"
    with Session(engine) as db:
        assert an.import_sheet(db, g, an.write_csv(rows, an.ADJ_COLUMNS), "HUMAN_ADJUDICATED") == 8
        db.commit()
        d02 = db.scalar(select(m.Scenario).where(m.Scenario.scenario_id == "D02"))
        ref = ws.load_reference(db, d02.id, "HUMAN_ADJUDICATED")
        assert ref["D02-U1"] == {"D10": "NEEDS_SUPPORT"} and ref["D02-U2"] == {}
    # A3 now plans and runs through the same policy with these payloads.
    svc, prov = service(env)
    run_id = svc.plan(cfg(conditions=["A3"], repetitions=1))
    asyncio.run(svc.execute(run_id))
    with Session(engine) as db:
        out = db.scalar(select(m.ExperimentResponse).where(m.ExperimentResponse.run_id == run_id,
                                                           m.ExperimentResponse.scenario_pk == d02.id))
        assert out.status == "COMPLETED", out.error
        first = out.output["turn_states"][0]["state"]
        assert first["concepts"]["D10"]["mastery"] == "NEEDS_SUPPORT" and first["misconceptions"] == {"M_D10": "CANDIDATE"}
    assert prov.kinds == []   # A3 makes no LLM call


# ------------------------------------------------------------------ pilot annotator
class PilotMock(RoutingMock):
    def __init__(self, name="mock", **kw):
        super().__init__(name=name, max_retries=0, **kw)

    async def _call(self, request, json_schema, schema_name):
        self.kinds.append(schema_name)
        self.calls.append((request, json_schema))
        data = json.loads(request.messages[0].content.split("\n", 1)[1])
        msg = data["current_student_message"]
        out = {"observations": [
                   {"concept_id": "D10", "correctness": "INCORRECT", "evidence_type": "N", "assistance": "NONE_OBSERVED",
                    "task_difficulty": "BASIC", "attribution": "STUDENT_OWN", "source_quote": msg, "reason": "mock",
                    "eligible": True, "misconception_events": [{"misconception_id": "M_D10", "signal": "ENDORSE"}]},
                   {"concept_id": "D11", "correctness": "CORRECT", "evidence_type": "W", "assistance": "HINT",
                    "task_difficulty": "BASIC", "attribution": "STUDENT_OWN", "source_quote": "not in the message",
                    "reason": "mock", "eligible": True, "misconception_events": []}],
               "judged_states": [{"concept_id": "D10", "mastery": "NEEDS_SUPPORT", "evidence_sufficiency": "LIMITED",
                                  "conflict": False}],
               "judged_misconceptions": [{"misconception_id": "M_D10", "status": "CANDIDATE"}]}
        return RawOutcome(json.dumps(out), FinishReason.STOP, TokenUsage(input_tokens=10, output_tokens=5),
                          actual_model=request.model)


def test_pilot_annotator_writes_pilot_labels_only(env):
    engine, g = env
    prov = PilotMock()
    with Session(engine) as db:
        with pytest.raises(pl.GateRefused, match="different provider family"):
            asyncio.run(pl.run_pilot(db, g, prov, model="m", scenario_ids=SC, analyzer_provider="mock"))
        res = asyncio.run(pl.run_pilot(db, g, prov, model="m", scenario_ids=SC, analyzer_provider="gemini"))
    assert res["label"] == "LLM-assisted pilot labels" and res["written"] == 8 and res["failed"] == []
    assert res["estimate"]["paid"] is False and res["estimate"]["calls"] == 8 and len(prov.kinds) == 8
    with Session(engine) as db:
        rows = list(db.scalars(select(m.HumanAnnotation)))
        assert {(r.label_source, r.labeller_model, r.reviewer_id) for r in rows} == {("LLM_ASSISTED_PILOT", "mock:m", None)}
        by = {r.message_ref: r.payload for r in rows}
        assert [o["concept_id"] for o in by["D02-U1"]["observations"]] == ["D10"]
        assert any("quote not in message" in p for p in by["D02-U1"]["problems"])
        assert by["D02-F"]["judged_states"] == {} and by["D02-F"]["turn_kind"] == "final"
        assert db.scalar(select(func.count()).select_from(m.TutorRun).where(m.TutorRun.purpose == "PILOT_ANNOTATOR")) == 8
        # the second call sees the pilot's own previous judgement, never later turns
        second = json.loads(prov.calls[1][0].messages[0].content.split("\n", 1)[1])
        assert second["your_previous_judgement"]["judged_states"]["D10"]["mastery"] == "NEEDS_SUPPORT"
        assert "D02-U3" not in json.dumps(second) and "3 because it was most recently pushed" not in json.dumps(second)
        with pytest.raises(pl.GateRefused, match="already exist"):
            asyncio.run(pl.run_pilot(db, g, prov, model="m", scenario_ids=SC, analyzer_provider="gemini"))
        # pilot labels feed analysis only under the pilot label
        assert ws.load_reference(db, rows[0].scenario_pk, "HUMAN_ADJUDICATED") == {}


def test_paid_pilot_is_gated_before_any_call(env):
    engine, g = env
    prov = PilotMock(name="anthropic")
    with Session(engine) as db:
        est, sha = pl.estimate(db, g, SC, "anthropic", "claude-haiku-5-5", 2000)
        assert est["paid"] and est["complete"] and est["cost_upper_usd"] > 0
        with pytest.raises(pl.GateRefused, match="not confirmed"):
            asyncio.run(pl.run_pilot(db, g, prov, model="claude-haiku-5-5", scenario_ids=SC, analyzer_provider="gemini"))
        with pytest.raises(pl.GateRefused, match="not confirmed"):
            asyncio.run(pl.run_pilot(db, g, prov, model="claude-haiku-5-5", scenario_ids=SC, analyzer_provider="gemini",
                                     confirmed_estimate_sha256="0" * 64))
        with pytest.raises(pl.GateRefused, match="unpriced"):
            asyncio.run(pl.run_pilot(db, g, prov, model="no-such-model", scenario_ids=SC, analyzer_provider="gemini"))
    assert prov.kinds == []


# ------------------------------------------------------------------ blinded ratings
def rating_rows(key, rater, guess_fn):
    rows = []
    for bid, it in key["items"].items():
        rows.append({"rater_id": rater, "blind_response_id": bid, "correctness": "4", "relevance": "4",
                     "pedagogical_fit": "3", "personalization": "3", "continuity": "3",
                     **{f: "NA" for f in rt.FLAGS}, "condition_guess": guess_fn(it["condition"]), "notes": ""})
    return an.write_csv(rows, rt.COLUMNS)


def test_rating_packets_import_and_blinding_check(env, tmp_path):
    engine, _ = env

    svc, prov = service(env)
    run_id = svc.plan(cfg(conditions=["B1", "B2", "B3", "B4", "B5"], repetitions=2))
    asyncio.run(svc.execute(run_id))
    with Session(engine) as db:   # simulate one failed cell to check it is reported, not substituted
        run = db.get(m.ExperimentRun, run_id)
        rep = run.frozen_config["rated_repetition"]["D03/B4"]
        d03 = db.scalar(select(m.Scenario).where(m.Scenario.scenario_id == "D03"))
        cell = db.scalar(select(m.ExperimentResponse).where(m.ExperimentResponse.run_id == run_id,
                                                            m.ExperimentResponse.scenario_pk == d03.id,
                                                            m.ExperimentResponse.condition == "B4",
                                                            m.ExperimentResponse.repetition == rep))
        cell.status, cell.error = "FAILED", "fixture failure"
        db.commit()
        with pytest.raises(ValueError, match="outside"):
            rt.export_packets(db, run_id, ["R1"], 3, tmp_path / "p", tmp_path / "p" / "key")
        man = rt.export_packets(db, run_id, ["R1", "R2"], 3, tmp_path / "packets", tmp_path / "researcher")
    assert man["responses"] == 9 and man["missing_or_failed"] == [
        {"scenario_id": "D03", "condition": "B4", "repetition": rep, "status": "FAILED", "error": "fixture failure"}]
    key = json.loads((tmp_path / "researcher" / "rating_key.json").read_text(encoding="utf-8"))
    with Session(engine) as db:
        rated = {r.id for r in db.scalars(select(m.ExperimentResponse).where(m.ExperimentResponse.run_id == run_id))
                 if run.frozen_config["rated_repetition"][f"{db.get(m.Scenario, r.scenario_pk).scenario_id}/{r.condition}"] == r.repetition}
    assert {it["experiment_response_id"] for it in key["items"].values()} <= {str(i) for i in rated}
    packet = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "packets").iterdir())
    for word in ("B1", "B2", "B3", "B4", "B5", "condition\":", "mock-model", "STATE block", "LEARNER INFORMATION"):
        assert word not in packet
    assert not any(p.name == "rating_key.json" for p in (tmp_path / "packets").iterdir())
    assert man["order"]["R1"] != man["order"]["R2"] and sorted(man["order"]["R1"]) == sorted(key["items"])

    code = rt.CONDITION_CODE
    with Session(engine) as db:
        bad = rating_rows(key, "R1", lambda c: "STATE").replace(",4,4,3,3,3,", ",6,4,3,3,3,", 1)
        with pytest.raises(rt.RatingError, match="1-5"):
            rt.import_ratings(db, bad, key)
        assert rt.import_ratings(db, rating_rows(key, "R1", lambda c: code.get(c, "STATE")), key) == 9
        assert rt.import_ratings(db, rating_rows(key, "R2", lambda c: "UNSURE"), key) == 9
        db.commit()
        with pytest.raises(rt.RatingError, match="already exists"):
            rt.import_ratings(db, rating_rows(key, "R2", lambda c: "UNSURE"), key)
        db.rollback()
        bc = rt.blinding_check(db, key)
    r1, r2 = bc["per_rater"]["R1"], bc["per_rater"]["R2"]
    assert r1["n"] == 7 and r1["correct"] == 7 and r1["p_unsure_as_wrong"] == pytest.approx(0.25 ** 7)
    assert r1["above_chance"] and bc["blinding_concern"]
    assert r2["correct"] == 0 and r2["p_unsure_as_wrong"] == 1.0 and r2["p_excluding_unsure"] is None and not r2["above_chance"]
