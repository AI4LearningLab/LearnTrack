"""Turn and state annotation: blinded reviewer packets, CSV import, agreement and adjudication (Stage 7).

Label sources stay separate (hard rule 3):
- HUMAN_INDEPENDENT: one reviewer's own labels, imported from that reviewer's sheet.
- HUMAN_ADJUDICATED: the adjudicated sheet. Only these feed A3 and the human-reference analysis.
- LLM_ASSISTED_PILOT: written by `app.annotation.pilot`, never through this importer.

Sheet format: datasets/templates/annotation_template_v1.1.csv (see its README).
Payload stored per (scenario, message, reviewer):
  {"turn_kind", "observations": [Observation fields + "eligible"], "judged_states": {cid: {mastery,
   evidence_sufficiency, conflict}}, "judged_misconceptions": {mid: status}, "adjudicated_opportunity_id"}
This is exactly what the runner's A3 item reads.
"""
from __future__ import annotations

import csv
import io
import json
import random
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.analysis import stats
from app.graph.repository import GraphRepository

COLUMNS = ["reviewer_id", "scenario_id", "message_id", "turn_kind", "concept_id", "evidence_type", "correctness",
           "assistance", "difficulty", "attribution", "source_quote", "eligible", "misconception_id", "signal",
           "rationale", "adjudicated_opportunity_id", "judged_mastery_after", "judged_sufficiency_after",
           "judged_conflict_after", "judged_misconception_status_after"]
ADJ_COLUMNS = COLUMNS + ["adjudication_status", "adjudication_note"]
OBS_COLS = ["evidence_type", "correctness", "assistance", "difficulty", "attribution", "source_quote", "eligible",
            "rationale"]
STATE_COLS = ["judged_mastery_after", "judged_sufficiency_after", "judged_conflict_after"]
ATTRIBUTION = ("STUDENT_OWN", "QUOTING_OTHER", "UNCLEAR")
JUDGED_MIS_STATUS = ("CANDIDATE", "ACTIVE", "RESOLVED", "RETRACTED")
EXPECTED_SIGNAL = {"P": "CORRECT", "N": "ENDORSE"}
HUMAN_SOURCES = ("HUMAN_INDEPENDENT", "HUMAN_ADJUDICATED")


class AnnotationError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__(f"{len(errors)} annotation error(s): " + "; ".join(errors[:20]))
        self.errors = errors


def _yn(v: str) -> bool | None:
    return {"Y": True, "N": False}.get(v.strip().upper()) if v.strip() else None


# ------------------------------------------------------------------ catalogue / dialogue
def catalogue(graph: GraphRepository, domain_id: str = "DSA") -> dict[str, set[str]]:
    """{local concept id: {local misconception ids}}"""
    return {c.local_id: {x.local_id for x in graph.misconceptions_for(c.id)} for c in graph.list_concepts(domain_id)}


def student_messages(sc: m.Scenario) -> list[tuple[str, str, str]]:
    """[(message_id, turn_kind, content)] for every student message, final query last. Dialogue only."""
    out = [(t["id"], "history", t["content"]) for t in sc.history if t["role"] == "student"]
    return out + [(sc.final["id"], "final", sc.final["content"])]


# ------------------------------------------------------------------ parse
def parse_sheet(text: str, cat: dict[str, set[str]], messages: dict[tuple[str, str], tuple[str, str]],
                *, adjudicated: bool = False) -> dict[tuple[str, str, str], dict]:
    """Validate a filled sheet. `messages`: {(scenario_id, message_id): (turn_kind, content)}.

    Returns {(reviewer_id, scenario_id, message_id): payload}. All errors are collected, then raised.
    """
    rd = csv.DictReader(io.StringIO(text))
    need = ADJ_COLUMNS if adjudicated else COLUMNS
    missing = [c for c in need if c not in (rd.fieldnames or [])]
    if missing:
        raise AnnotationError([f"missing columns: {', '.join(missing)}"])
    errs: list[str] = []
    mis_concept = {mid: c for c, ms in cat.items() for mid in ms}
    obs: dict = defaultdict(dict)          # (key) -> {concept: obs}
    states: dict = defaultdict(dict)
    mstat: dict = defaultdict(dict)
    signals: dict = defaultdict(lambda: defaultdict(dict))
    opp: dict = {}
    keys: list = []
    for n, raw in enumerate(rd, start=2):
        r = {k: (raw.get(k) or "").strip() for k in need}
        where = f"line {n}"
        if adjudicated and r["adjudication_status"] not in ("AGREED", "RESOLVED"):
            errs.append(f"{where}: adjudication_status must be AGREED or RESOLVED (got {r['adjudication_status'] or 'blank'})")
        if not r["reviewer_id"]:
            errs.append(f"{where}: reviewer_id is required")
        sm = (r["scenario_id"], r["message_id"])
        if sm not in messages:
            errs.append(f"{where}: unknown student message {sm[0]}/{sm[1]}")
            continue
        kind, content = messages[sm]
        if r["turn_kind"] != kind:
            errs.append(f"{where}: turn_kind must be '{kind}' for {sm[1]}")
        key = (r["reviewer_id"], *sm)
        if key not in opp:
            keys.append(key)
            opp[key] = None
        if r["adjudicated_opportunity_id"]:
            if opp[key] not in (None, r["adjudicated_opportunity_id"]):
                errs.append(f"{where}: conflicting adjudicated_opportunity_id for {sm[1]}")
            opp[key] = r["adjudicated_opportunity_id"]
        cid = r["concept_id"]
        if not cid:
            if any(r[c] for c in OBS_COLS + STATE_COLS + ["misconception_id", "signal", "judged_misconception_status_after"]):
                errs.append(f"{where}: values given without concept_id")
            continue
        if cid not in cat:
            errs.append(f"{where}: unknown concept_id {cid}")
            continue
        if r["evidence_type"]:
            o = _parse_obs(r, content, where, errs)
            if o is not None:
                prev = obs[key].get(cid)
                if prev is not None and prev != o:
                    errs.append(f"{where}: second, different observation for {cid} in {sm[1]}")
                obs[key][cid] = o
        elif any(r[c] for c in OBS_COLS):
            errs.append(f"{where}: observation fields given without evidence_type")
        if any(r[c] for c in STATE_COLS):
            if kind == "final":
                errs.append(f"{where}: final-query rows carry no judged state (assessed separately)")
            else:
                st = _parse_state(r, where, errs)
                if st is not None:
                    if states[key].get(cid, st) != st:
                        errs.append(f"{where}: conflicting judged state for {cid}")
                    states[key][cid] = st
        mid = r["misconception_id"]
        if mid:
            if mis_concept.get(mid) != cid:
                errs.append(f"{where}: misconception {mid} does not belong to concept {cid}")
                continue
            if r["signal"]:
                if r["signal"] not in ("ENDORSE", "CORRECT"):
                    errs.append(f"{where}: signal must be ENDORSE or CORRECT")
                else:
                    signals[key][cid][mid] = r["signal"]
            s = r["judged_misconception_status_after"]
            if s:
                if kind == "final":
                    errs.append(f"{where}: final-query rows carry no judged misconception status")
                elif s not in JUDGED_MIS_STATUS:
                    errs.append(f"{where}: judged_misconception_status_after must be one of {JUDGED_MIS_STATUS}")
                else:
                    mstat[key][mid] = s
        elif r["signal"] or r["judged_misconception_status_after"]:
            errs.append(f"{where}: signal/status given without misconception_id")
    out = {}
    for key in keys:
        observations = []
        for cid, o in sorted(obs[key].items()):
            evs = [{"misconception_id": mid, "signal": sg} for mid, sg in sorted(signals[key][cid].items())]
            exp = EXPECTED_SIGNAL.get(o["evidence_type"])
            if any(e["signal"] != exp for e in evs):
                errs.append(f"{key[1]}/{key[2]} {cid}: signals must be {exp or 'absent'} for evidence type {o['evidence_type']}")
            observations.append({**o, "misconception_events": evs})
        for cid in signals[key]:
            if cid not in obs[key] and signals[key][cid]:
                errs.append(f"{key[1]}/{key[2]} {cid}: misconception signal without an observation")
        out[key] = {"turn_kind": messages[key[1:]][0], "observations": observations,
                    "judged_states": dict(sorted(states[key].items())),
                    "judged_misconceptions": dict(sorted(mstat[key].items())),
                    "adjudicated_opportunity_id": opp[key]}
    if errs:
        raise AnnotationError(errs)
    return out


def _parse_obs(r, content, where, errs) -> dict | None:
    bad = []
    if r["evidence_type"] not in m.EVIDENCE_TYPES:
        bad.append("evidence_type")
    if r["correctness"] not in m.CORRECTNESS:
        bad.append("correctness")
    if r["assistance"] not in m.ASSISTANCE:
        bad.append("assistance")
    if r["difficulty"] not in m.DIFFICULTY:
        bad.append("difficulty")
    if r["attribution"] not in ATTRIBUTION:
        bad.append("attribution")
    eligible = _yn(r["eligible"])
    if eligible is None:
        bad.append("eligible (Y/N)")
    if not r["source_quote"] or r["source_quote"] not in content:
        bad.append("source_quote (must be an exact quotation of this message)")
    if bad:
        errs.append(f"{where}: invalid {', '.join(bad)}")
        return None
    return {"concept_id": r["concept_id"], "correctness": r["correctness"], "evidence_type": r["evidence_type"],
            "assistance": r["assistance"], "task_difficulty": r["difficulty"], "attribution": r["attribution"],
            "source_quote": r["source_quote"], "reason": r["rationale"], "eligible": eligible}


def _parse_state(r, where, errs) -> dict | None:
    conflict = _yn(r["judged_conflict_after"])
    if r["judged_mastery_after"] not in m.MASTERY or r["judged_sufficiency_after"] not in m.SUFFICIENCY or conflict is None:
        errs.append(f"{where}: judged state needs mastery {m.MASTERY}, sufficiency {m.SUFFICIENCY} and conflict Y/N")
        return None
    return {"mastery": r["judged_mastery_after"], "evidence_sufficiency": r["judged_sufficiency_after"],
            "conflict": conflict}


# ------------------------------------------------------------------ payload -> rows (inverse of parse)
def payload_rows(reviewer: str, scenario_id: str, message_id: str, payload: dict,
                 mis_concept: dict[str, str]) -> list[dict]:
    """Canonical rows: one (concept, no misconception) row with observation + state, then one row per misconception."""
    yn = lambda b: "" if b is None else ("Y" if b else "N")
    base = {"reviewer_id": reviewer, "scenario_id": scenario_id, "message_id": message_id,
            "turn_kind": payload["turn_kind"], "adjudicated_opportunity_id": payload.get("adjudicated_opportunity_id") or ""}
    obs = {o["concept_id"]: o for o in payload.get("observations", [])}
    js = payload.get("judged_states", {})
    jm = payload.get("judged_misconceptions", {})
    concepts = sorted(set(obs) | set(js) | {mis_concept[x] for x in jm})
    rows = []
    for cid in concepts:
        o, s = obs.get(cid), js.get(cid)
        rows.append({**{c: "" for c in COLUMNS}, **base, "concept_id": cid, **({
            "evidence_type": o["evidence_type"], "correctness": o["correctness"], "assistance": o["assistance"],
            "difficulty": o["task_difficulty"], "attribution": o["attribution"], "source_quote": o["source_quote"],
            "eligible": yn(o["eligible"]), "rationale": o.get("reason", "")} if o else {}), **({
            "judged_mastery_after": s["mastery"], "judged_sufficiency_after": s["evidence_sufficiency"],
            "judged_conflict_after": yn(s["conflict"])} if s else {})})
        sig = {e["misconception_id"]: e["signal"] for e in (o or {}).get("misconception_events", [])}
        for mid in sorted(set(sig) | {x for x in jm if mis_concept[x] == cid}):
            rows.append({**{c: "" for c in COLUMNS}, **base, "concept_id": cid, "misconception_id": mid,
                         "signal": sig.get(mid, ""), "judged_misconception_status_after": jm.get(mid, "")})
    return rows or [{**{c: "" for c in COLUMNS}, **base}]


def write_csv(rows: list[dict], columns: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


# ------------------------------------------------------------------ DB helpers
def _scenarios(db: Session, scenario_ids: list[str], dataset_version_id: uuid.UUID | None = None) -> dict[str, m.Scenario]:
    stmt = select(m.Scenario).where(m.Scenario.scenario_id.in_(scenario_ids))
    if dataset_version_id is not None:
        stmt = stmt.where(m.Scenario.dataset_version_id == dataset_version_id)
    rows = list(db.scalars(stmt))
    out: dict[str, m.Scenario] = {}
    for r in rows:
        if r.scenario_id in out:
            raise ValueError(f"scenario {r.scenario_id} exists in several dataset versions; pass dataset_version_id")
        out[r.scenario_id] = r
    unknown = sorted(set(scenario_ids) - set(out))
    if unknown:
        raise ValueError(f"unknown scenarios: {', '.join(unknown)}")
    return out


def reviewer_user(db: Session, code: str) -> m.User:
    """Pseudonymous reviewer account (no personal data; cannot log in: password hash is not a hash)."""
    email = f"reviewer-{code.lower()}@reviewers.learntrack.invalid"
    u = db.scalar(select(m.User).where(m.User.email == email))
    if u is None:
        u = m.User(email=email, password_hash="!disabled", role="REVIEWER")
        db.add(u)
        db.flush()
    return u


def _message_index(scen: dict[str, m.Scenario]) -> dict[tuple[str, str], tuple[str, str]]:
    return {(sid, mid): (kind, content) for sid, sc in scen.items() for mid, kind, content in student_messages(sc)}


# ------------------------------------------------------------------ packets
def export_packets(db: Session, graph: GraphRepository, scenario_ids: list[str], reviewers: list[str], seed: int,
                   out_dir: Path, dataset_version_id: uuid.UUID | None = None) -> dict:
    """Blinded reviewer packets: dialogue only (no category, target, provenance or model output),
    scenario order shuffled per reviewer with a recorded seed."""
    scen = _scenarios(db, scenario_ids, dataset_version_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    cat_payload = [{"id": c.local_id, "name": c.name, "learning_objective": c.learning_objective,
                    "misconceptions": [{"id": x.local_id, "incorrect_belief": x.claim}
                                       for x in graph.misconceptions_for(c.id)]} for c in graph.list_concepts("DSA")]
    (out_dir / "catalogue.json").write_text(json.dumps(cat_payload, indent=2) + "\n", encoding="utf-8")
    order = {}
    for rev in reviewers:
        ids = sorted(scen)
        random.Random(f"{seed}:{rev}").shuffle(ids)
        order[rev] = ids
        rows, md = [], [f"# Annotation packet for reviewer {rev}\n",
                        "Synthetic draft dialogues (not real student data). Label each student message in order, "
                        "without reading ahead. Final queries are assessed separately.\n"]
        for sid in ids:
            sc = scen[sid]
            md.append(f"\n## Scenario {sid}\n")
            for t in sc.history:
                md.append(f"- **{t['role']}** ({t['id']}, {t['session']}): {t['content']}")
            md.append(f"- **final query** ({sc.final['id']}): {sc.final['content']}")
            for mid, kind, _ in student_messages(sc):
                rows.append({**{c: "" for c in COLUMNS}, "reviewer_id": rev, "scenario_id": sid, "message_id": mid,
                             "turn_kind": kind})
        (out_dir / f"annotation_{rev}.csv").write_text(write_csv(rows, COLUMNS), encoding="utf-8", newline="")
        (out_dir / f"dialogues_{rev}.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="")
    manifest = {"seed": seed, "reviewers": reviewers, "scenario_order": order, "contains": "dialogue only",
                "data_status": "synthetic draft"}
    (out_dir / "packet_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


# ------------------------------------------------------------------ import
def import_sheet(db: Session, graph: GraphRepository, text: str, label_source: str,
                 dataset_version_id: uuid.UUID | None = None) -> int:
    """Import a filled human sheet as SUBMITTED rows. Refuses to overwrite existing labels."""
    if label_source not in HUMAN_SOURCES:
        raise ValueError(f"this importer only takes human sheets {HUMAN_SOURCES}; pilot labels use app.annotation.pilot")
    sids = sorted({r["scenario_id"] for r in csv.DictReader(io.StringIO(text)) if r.get("scenario_id")})
    scen = _scenarios(db, sids, dataset_version_id)
    parsed = parse_sheet(text, catalogue(graph), _message_index(scen), adjudicated=label_source == "HUMAN_ADJUDICATED")
    now = datetime.now(UTC)
    for (rev, sid, mid), payload in parsed.items():
        user = reviewer_user(db, rev)
        exists = db.scalar(select(m.HumanAnnotation.id).where(
            m.HumanAnnotation.scenario_pk == scen[sid].id, m.HumanAnnotation.message_ref == mid,
            m.HumanAnnotation.reviewer_id == user.id, m.HumanAnnotation.label_source == label_source))
        if exists:
            raise ValueError(f"{label_source} labels already exist for {rev} {sid}/{mid}; not overwritten")
        db.add(m.HumanAnnotation(scenario_pk=scen[sid].id, message_ref=mid, reviewer_id=user.id,
                                 label_source=label_source, payload=payload, status="SUBMITTED", submitted_at=now))
    db.flush()
    return len(parsed)


def _load(db: Session, scen: dict[str, m.Scenario], label_source: str) -> dict[str, dict[tuple[str, str], dict]]:
    """{reviewer_code_or_model: {(scenario_id, message_id): payload}}"""
    by_pk = {sc.id: sid for sid, sc in scen.items()}
    out: dict = defaultdict(dict)
    for a, email in db.execute(select(m.HumanAnnotation, m.User.email).outerjoin(
            m.User, m.User.id == m.HumanAnnotation.reviewer_id).where(
            m.HumanAnnotation.scenario_pk.in_(list(by_pk)), m.HumanAnnotation.label_source == label_source,
            m.HumanAnnotation.status == "SUBMITTED")):
        who = email.split("@")[0].removeprefix("reviewer-").upper() if email else a.labeller_model
        out[who][(by_pk[a.scenario_pk], a.message_ref)] = a.payload
    return out


# ------------------------------------------------------------------ agreement (before adjudication)
def _units(payloads: list[dict | None]):
    ev, ms, mi = [], [], []
    for p in payloads:
        p = p or {"observations": [], "judged_states": {}, "judged_misconceptions": {}, "turn_kind": "history"}
        ev.append({o["concept_id"]: o["evidence_type"] for o in p["observations"]})
        ms.append({c: s["mastery"] for c, s in p["judged_states"].items()})
        mi.append(dict(p["judged_misconceptions"]))
    return ev, ms, mi


def agreement(db: Session, scenario_ids: list[str], reviewers: tuple[str, str] | None = None,
              label_source: str = "HUMAN_INDEPENDENT", dataset_version_id: uuid.UUID | None = None) -> dict:
    """Cohen's kappa and percent agreement between two label sets, computed BEFORE adjudication.

    Units: (message, concept) for evidence type (absent = NONE) and judged mastery (absent = UNKNOWN,
    history messages only); (message, misconception) for judged status (absent = NONE).
    """
    scen = _scenarios(db, scenario_ids, dataset_version_id)
    sets = _load(db, scen, label_source)
    reviewers = reviewers or tuple(sorted(sets))
    if len(reviewers) != 2 or any(r not in sets for r in reviewers):
        raise ValueError(f"need exactly two reviewers with {label_source} labels; found {sorted(sets)}")
    a, b = sets[reviewers[0]], sets[reviewers[1]]
    msgs = sorted(set(a) | set(b))
    pairs = {"evidence_type": ([], []), "mastery": ([], []), "misconception_status": ([], [])}
    for k in msgs:
        (ea, eb), (ma, mb), (ia, ib) = _units([a.get(k), b.get(k)])
        for c in sorted(set(ea) | set(eb)):
            pairs["evidence_type"][0].append(ea.get(c, "NONE"))
            pairs["evidence_type"][1].append(eb.get(c, "NONE"))
        if (a.get(k) or b.get(k))["turn_kind"] == "history":
            for c in sorted(set(ma) | set(mb)):
                pairs["mastery"][0].append(ma.get(c, "UNKNOWN"))
                pairs["mastery"][1].append(mb.get(c, "UNKNOWN"))
            for x in sorted(set(ia) | set(ib)):
                pairs["misconception_status"][0].append(ia.get(x, "NONE"))
                pairs["misconception_status"][1].append(ib.get(x, "NONE"))
    label = "LLM-assisted pilot labels" if label_source == "LLM_ASSISTED_PILOT" else "human labels, before adjudication"
    return {"label": label, "label_source": label_source, "reviewers": list(reviewers), "messages": len(msgs),
            "missing_messages": {reviewers[0]: sorted(f"{s}/{x}" for s, x in set(b) - set(a)),
                                 reviewers[1]: sorted(f"{s}/{x}" for s, x in set(a) - set(b))},
            **{name: {"n": len(x), "cohen_kappa": stats.cohen_kappa(x, y) if x else None,
                      "percent_agreement": stats.percent_agreement(x, y) if x else None}
               for name, (x, y) in pairs.items()}}


# ------------------------------------------------------------------ adjudication
def adjudication_sheet(db: Session, graph: GraphRepository, scenario_ids: list[str], reviewers: tuple[str, str],
                       adjudicator: str = "ADJ", dataset_version_id: uuid.UUID | None = None) -> tuple[str, int]:
    """Prefilled adjudication sheet: agreed values are filled (AGREED); any field the two reviewers
    disagree on is blank and the row is UNRESOLVED with both values in the note. The adjudicator fills
    the blanks and sets RESOLVED; the importer refuses UNRESOLVED rows."""
    scen = _scenarios(db, scenario_ids, dataset_version_id)
    sets = _load(db, scen, "HUMAN_INDEPENDENT")
    if any(r not in sets for r in reviewers):
        raise ValueError(f"missing independent labels for {[r for r in reviewers if r not in sets]}")
    mis_concept = {mid: c for c, ms in catalogue(graph).items() for mid in ms}
    out, unresolved = [], 0
    for sid in sorted(scen):
        for mid, kind, _ in student_messages(scen[sid]):
            empty = {"turn_kind": kind, "observations": [], "judged_states": {}, "judged_misconceptions": {}}
            rows = [payload_rows(r, sid, mid, sets[r].get((sid, mid), empty), mis_concept) for r in reviewers]
            keyed = [{(x["concept_id"], x["misconception_id"]): x for x in rs} for rs in rows]
            for key in sorted(set(keyed[0]) | set(keyed[1])):
                ra, rb = (k.get(key, {}) for k in keyed)
                row = {c: "" for c in ADJ_COLUMNS}
                row.update(reviewer_id=adjudicator, scenario_id=sid, message_id=mid, turn_kind=kind,
                           concept_id=key[0], misconception_id=key[1])
                notes = []
                for c in COLUMNS[4:]:
                    va, vb = ra.get(c, ""), rb.get(c, "")
                    if va == vb:
                        row[c] = va
                    else:
                        notes.append(f"{c}: {reviewers[0]}={va or '-'} | {reviewers[1]}={vb or '-'}")
                row["adjudication_status"] = "UNRESOLVED" if notes else "AGREED"
                row["adjudication_note"] = "; ".join(notes)
                unresolved += bool(notes)
                out.append(row)
    return write_csv(out, ADJ_COLUMNS), unresolved
