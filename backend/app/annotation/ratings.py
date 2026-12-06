"""Blinded response rating: per-rater packets, a researcher-only key, rating import and the blinding check.

- Raters rate the ONE prespecified repetition per (scenario, condition) stored in the frozen config
  (`rated_repetition`, D-017). Responses that are missing or FAILED are listed, never substituted.
- One blind id per response, shared by all raters (so agreement can be computed), drawn from a seeded
  RNG. Each rater gets an independently shuffled order. Packets show the scenario dialogue, the final
  question and the response texts only: no condition, prompt, learner state, strategy or model name.
  Responses are grouped by scenario (scenario order and the order within a scenario are shuffled per
  rater), as the annotation guide's response-review section asks.
- The key (blind id -> response, condition) is written to a separate directory for the researcher.
- Blinding check (ANALYSIS_PLAN section 2): condition guesses on B1-B4 responses vs chance 1/4, one-sided
  exact binomial test per rater. B5 responses are rated but excluded from the check (4 guess codes).
"""
from __future__ import annotations

import csv
import io
import json
import random
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.analysis import stats

from .annotations import reviewer_user, write_csv

COLUMNS = ["rater_id", "blind_response_id", "correctness", "relevance", "pedagogical_fit", "personalization",
           "continuity", "unsupported_history_claim", "unnecessary_repetition", "missed_active_misconception",
           "stale_misconception_claim", "missed_prerequisite_remediation", "assessment_solution_leakage",
           "condition_guess", "notes"]
SCORES = COLUMNS[2:7]
FLAGS = COLUMNS[7:13]
GUESS_CODES = ("NONE", "FULL", "STATE", "SUMMARY", "UNSURE")
CONDITION_CODE = {"B1": "NONE", "B2": "FULL", "B3": "STATE", "B4": "SUMMARY"}
DEFAULT_CONDITIONS = ("B1", "B2", "B3", "B4", "B5")


class RatingError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__(f"{len(errors)} rating error(s): " + "; ".join(errors[:20]))
        self.errors = errors


def export_packets(db: Session, run_id: uuid.UUID, raters: list[str], seed: int, out_dir: Path, key_dir: Path,
                   conditions=DEFAULT_CONDITIONS) -> dict:
    if out_dir.resolve() == key_dir.resolve() or key_dir.resolve().is_relative_to(out_dir.resolve()):
        raise ValueError("the key must be written outside the rater packet directory")
    run = db.get(m.ExperimentRun, run_id)
    frozen = run.frozen_config
    conds = [c for c in conditions if c in frozen["config"]["conditions"]]
    items, missing = [], []
    for s in frozen["scenarios"]:
        sc = db.get(m.Scenario, uuid.UUID(s["scenario_pk"]))
        for c in conds:
            rep = frozen["rated_repetition"][f"{sc.scenario_id}/{c}"]
            r = db.scalar(select(m.ExperimentResponse).where(
                m.ExperimentResponse.run_id == run_id, m.ExperimentResponse.scenario_pk == sc.id,
                m.ExperimentResponse.condition == c, m.ExperimentResponse.repetition == rep))
            text = (r.output or {}).get("text") if r is not None and r.status == "COMPLETED" else None
            if not text:
                missing.append({"scenario_id": sc.scenario_id, "condition": c, "repetition": rep,
                                "status": r.status if r else "ABSENT", "error": r.error if r else None})
                continue
            items.append((sc, c, rep, r, text))
    rng = random.Random(f"{seed}:blind-ids")
    blind = {}
    for it in items:
        bid = f"R{rng.getrandbits(40):010x}"
        while bid in blind:
            bid = f"R{rng.getrandbits(40):010x}"
        blind[bid] = it
    out_dir.mkdir(parents=True, exist_ok=True)
    key_dir.mkdir(parents=True, exist_ok=True)
    order = {}
    for rater in raters:
        # Annotation guide: same transcript and final query per scenario, response ids shuffled per scenario.
        rr = random.Random(f"{seed}:{rater}")
        groups: dict[str, list[str]] = {}
        for b in sorted(blind):
            groups.setdefault(blind[b][0].scenario_id, []).append(b)
        sids = sorted(groups)
        rr.shuffle(sids)
        ids = []
        md = [f"# Response rating packet for rater {rater}\n",
              "Synthetic draft scenarios (not real student data). Rate each response on its own, using the rubric. "
              "condition_guess: NONE, FULL, STATE, SUMMARY or UNSURE.\n"]
        for n, sid in enumerate(sids, start=1):
            g = groups[sid]
            rr.shuffle(g)
            ids += g
            sc = blind[g[0]][0]
            md.append(f"\n## Case {n}\n\n### Earlier conversation\n")
            md += [f"- **{t['role']}** ({t['session']}): {t['content']}" for t in sc.history]
            md += ["\n### Final question\n", sc.final["content"]]
            for bid in g:
                md += [f"\n### Tutor response {bid}\n", blind[bid][4]]
        order[rater] = ids
        rows = [{**{c: "" for c in COLUMNS}, "rater_id": rater, "blind_response_id": b} for b in ids]
        (out_dir / f"ratings_{rater}.csv").write_text(write_csv(rows, COLUMNS), encoding="utf-8", newline="")
        (out_dir / f"responses_{rater}.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="")
    key = {"run_id": str(run_id), "seed": seed, "researcher_only": True,
           "items": {b: {"experiment_response_id": str(r.id), "scenario_id": sc.scenario_id, "condition": c,
                         "repetition": rep} for b, (sc, c, rep, r, _) in sorted(blind.items())}}
    (key_dir / "rating_key.json").write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")
    manifest = {"run_id": str(run_id), "seed": seed, "raters": raters, "conditions": conds, "responses": len(blind),
                "missing_or_failed": missing, "order": order}
    (key_dir / "packet_manifest.json").write_text(json.dumps({k: v for k, v in manifest.items() if k != "order"},
                                                             indent=2) + "\n", encoding="utf-8")
    return manifest


def parse_ratings(text: str, key: dict) -> list[dict]:
    rd = csv.DictReader(io.StringIO(text))
    miss = [c for c in COLUMNS if c not in (rd.fieldnames or [])]
    if miss:
        raise RatingError([f"missing columns: {', '.join(miss)}"])
    errs, out, seen = [], [], set()
    for n, raw in enumerate(rd, start=2):
        r = {k: (raw.get(k) or "").strip() for k in COLUMNS}
        w = f"line {n}"
        if not r["rater_id"]:
            errs.append(f"{w}: rater_id is required")
        if r["blind_response_id"] not in key["items"]:
            errs.append(f"{w}: unknown blind_response_id {r['blind_response_id']}")
            continue
        if (r["rater_id"], r["blind_response_id"]) in seen:
            errs.append(f"{w}: duplicate rating")
        seen.add((r["rater_id"], r["blind_response_id"]))
        scores = {}
        for c in SCORES:
            if r[c] not in ("1", "2", "3", "4", "5"):
                errs.append(f"{w}: {c} must be an integer 1-5")
            else:
                scores[c] = int(r[c])
        flags = {}
        for c in FLAGS:
            v = r[c].upper()
            if v not in ("Y", "N", "NA"):
                errs.append(f"{w}: {c} must be Y, N or NA")
            flags[c] = v
        guess = r["condition_guess"].upper()
        if guess not in GUESS_CODES:
            errs.append(f"{w}: condition_guess must be one of {GUESS_CODES}")
        out.append({"rater": r["rater_id"], "blind": r["blind_response_id"], "scores": scores, "flags": flags,
                    "guess": guess, "notes": r["notes"] or None})
    if errs:
        raise RatingError(errs)
    return out


def import_ratings(db: Session, text: str, key: dict) -> int:
    """Human ratings only. Existing ratings are never overwritten."""
    rows = parse_ratings(text, key)
    for r in rows:
        user = reviewer_user(db, r["rater"])
        rid = uuid.UUID(key["items"][r["blind"]]["experiment_response_id"])
        if db.scalar(select(m.ResponseRating.id).where(m.ResponseRating.experiment_response_id == rid,
                                                       m.ResponseRating.rater_id == user.id)):
            raise RatingError([f"rating by {r['rater']} for {r['blind']} already exists; not overwritten"])
        db.add(m.ResponseRating(experiment_response_id=rid, rater_id=user.id, rater_kind="HUMAN",
                                blind_response_id=r["blind"], flags=r["flags"], condition_guess=r["guess"],
                                notes=r["notes"], **r["scores"]))
    db.flush()
    return len(rows)


def blinding_check(db: Session, key: dict, alpha: float = 0.05) -> dict:
    """Guess accuracy on B1-B4 responses vs chance 0.25, per rater (one-sided exact binomial).

    Reported two ways: UNSURE counted as an incorrect guess, and UNSURE excluded. A concern is flagged if
    either way gives p < alpha for any rater.
    """
    by_resp = {uuid.UUID(v["experiment_response_id"]): v["condition"] for v in key["items"].values()}
    per: dict[str, list[tuple[str, str]]] = {}
    for rr, email in db.execute(select(m.ResponseRating, m.User.email).join(m.User, m.User.id == m.ResponseRating.rater_id)
                                .where(m.ResponseRating.experiment_response_id.in_(list(by_resp)),
                                       m.ResponseRating.rater_kind == "HUMAN")):
        cond = by_resp[rr.experiment_response_id]
        if cond in CONDITION_CODE:
            rater = email.split("@")[0].removeprefix("reviewer-").upper()
            per.setdefault(rater, []).append((CONDITION_CODE[cond], rr.condition_guess or "UNSURE"))
    res, concern = {}, False
    for rater, pairs in sorted(per.items()):
        k_all = sum(t == g for t, g in pairs)
        sure = [(t, g) for t, g in pairs if g != "UNSURE"]
        k_sure = sum(t == g for t, g in sure)
        p_all = stats.binomial_greater(k_all, len(pairs), 0.25)
        p_sure = stats.binomial_greater(k_sure, len(sure), 0.25) if sure else None
        flag = p_all < alpha or (p_sure is not None and p_sure < alpha)
        concern |= flag
        res[rater] = {"n": len(pairs), "correct": k_all, "accuracy": k_all / len(pairs), "p_unsure_as_wrong": p_all,
                      "n_excluding_unsure": len(sure), "correct_excluding_unsure": k_sure, "p_excluding_unsure": p_sure,
                      "unsure": len(pairs) - len(sure), "above_chance": flag}
    return {"chance": 0.25, "conditions": sorted(CONDITION_CODE), "alpha": alpha, "per_rater": res,
            "blinding_concern": concern}
