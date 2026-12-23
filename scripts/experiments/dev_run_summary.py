"""Descriptive summary of one development experiment run (ANALYSIS_PLAN section 6 + item status).

EXPLORATORY: development split only, synthetic draft scenarios, no reference labels involved.
Reads only recorded rows (experiment_responses, experiment_replays, tutor_runs); computes no quality metric.

Usage (inside the backend container): python /path/dev_run_summary.py RUN_ID > out.json
"""
from __future__ import annotations

import json
import statistics
import sys
import uuid
from collections import Counter, defaultdict

from sqlalchemy import select

from app import models as m
from app.core.config import get_settings
from app.core.db import make_engine, make_session_factory


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def main(run_id: str) -> dict:
    rid = uuid.UUID(run_id)
    sf = make_session_factory(make_engine(get_settings().database_url))
    with sf() as db:
        run = db.get(m.ExperimentRun, rid)
        items = db.scalars(select(m.ExperimentResponse).where(m.ExperimentResponse.run_id == rid)).all()
        calls = db.scalars(select(m.TutorRun).where(m.TutorRun.experiment_run_id == rid)).all()
        replays = db.scalars(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == rid)).all()

        by_cond: dict[str, Counter] = defaultdict(Counter)
        failed_turns: dict[str, int] = Counter()
        turns: dict[str, int] = Counter()
        lengths: dict[str, list[int]] = defaultdict(list)
        failures = []
        for it in items:
            by_cond[it.condition][it.status] += 1
            if it.status == "FAILED":
                failures.append({"condition": it.condition, "repetition": it.repetition,
                                 "attempts": it.attempts, "error": (it.error or "")[:200]})
            out = it.output or {}
            if "turn_states" in out:
                turns[it.condition] += len(out["turn_states"])
                failed_turns[it.condition] += len(out.get("failed_turns", []))
            if it.tutor_run_id is not None:
                tr = db.get(m.TutorRun, it.tutor_run_id)
                if tr and tr.output_text:
                    lengths[it.condition].append(len(tr.output_text))

        per_stage = {}
        for purpose in sorted({c.purpose for c in calls}):
            cs = [c for c in calls if c.purpose == purpose]
            ok = [c for c in cs if c.error is None]
            dur = [float(c.duration_ms) for c in ok if c.duration_ms is not None]
            per_stage[purpose] = {
                "calls": len(cs), "errors": len(cs) - len(ok),
                "error_kinds": dict(Counter((c.error or "").split(":")[0] for c in cs if c.error)),
                "latency_ms_median": pct(dur, 0.5), "latency_ms_p95": pct(dur, 0.95),
                "input_tokens_total": sum(c.input_tokens or 0 for c in ok),
                "output_tokens_total": sum(c.output_tokens or 0 for c in ok),
                "reasoning_tokens_total": sum(c.reasoning_tokens or 0 for c in ok),
                "input_tokens_median": pct([c.input_tokens for c in ok if c.input_tokens is not None], 0.5),
                "output_tokens_median": pct([c.output_tokens for c in ok if c.output_tokens is not None], 0.5),
                "finish_reasons": dict(Counter(c.finish_reason for c in ok)),
                "estimated_cost_usd": round(sum(float(c.estimated_cost_usd or 0) for c in cs), 6),
                "retries_total": sum(c.retry_count for c in cs),
            }
        return {
            "labels": ["EXPLORATORY", "development split only", "synthetic draft scenarios",
                       "descriptive: no quality metric, no reference labels"],
            "run_id": run_id, "status": run.status, "estimate_sha256": run.cost_estimate_sha256,
            "config_sha256": run.config_sha256,
            "items_by_condition": {k: dict(v) for k, v in sorted(by_cond.items())},
            "state_turns": {c: {"turns": turns[c], "failed_turns": failed_turns[c]} for c in sorted(turns)},
            "replays": dict(Counter(r.status for r in replays)),
            "tutor_response_chars": {c: {"n": len(v), "median": pct(v, 0.5), "p95": pct(v, 0.95)}
                                     for c, v in sorted(lengths.items())},
            "per_stage": per_stage,
            "total_calls": len(calls),
            "total_estimated_cost_usd": round(sum(float(c.estimated_cost_usd or 0) for c in calls), 6),
            "cost_note": "list-price estimate from recorded tokens; a free-tier Gemini key is not billed",
            "failed_items": failures,
        }


if __name__ == "__main__":
    json.dump(main(sys.argv[1]), sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
