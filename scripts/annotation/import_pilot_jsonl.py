"""Import LLM-assisted pilot labels exported as JSONL from another database (D-072).

Rows are matched by scenario_id + message_ref (UUIDs differ between databases). Only label_source
LLM_ASSISTED_PILOT is accepted; existing rows for the same scenario/message/source are never overwritten.
The file's sha256 is printed so the import can be cited.

Usage (inside the backend container): python import_pilot_jsonl.py FILE.jsonl
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime

from sqlalchemy import select

from app import models as m
from app.core.config import get_settings
from app.core.db import make_engine, make_session_factory


def main(path: str) -> dict:
    raw = open(path, "rb").read()
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    sf = make_session_factory(make_engine(get_settings().database_url))
    errors, inserted = [], 0
    with sf() as db:
        for i, r in enumerate(rows, 1):
            if r.get("label_source") != "LLM_ASSISTED_PILOT" or not r.get("labeller_model"):
                errors.append(f"row {i}: not an LLM_ASSISTED_PILOT row with labeller_model")
                continue
            scs = db.scalars(select(m.Scenario).where(m.Scenario.scenario_id == r["scenario_id"])).all()
            if len(scs) != 1:
                errors.append(f"row {i}: scenario {r['scenario_id']!r} matched {len(scs)} rows")
                continue
            sc = scs[0]
            if r["message_ref"] not in {t["id"] for t in sc.history} | {sc.final.get("id")}:
                errors.append(f"row {i}: {r['message_ref']} is not a message of {r['scenario_id']}")
                continue
            if db.scalar(select(m.HumanAnnotation).where(
                    m.HumanAnnotation.scenario_pk == sc.id, m.HumanAnnotation.message_ref == r["message_ref"],
                    m.HumanAnnotation.label_source == "LLM_ASSISTED_PILOT")) is not None:
                errors.append(f"row {i}: label already exists for {r['message_ref']} (never overwritten)")
                continue
            db.add(m.HumanAnnotation(scenario_pk=sc.id, message_ref=r["message_ref"], reviewer_id=None,
                                     label_source="LLM_ASSISTED_PILOT", labeller_model=r["labeller_model"],
                                     payload=r["payload"], status=r["status"],
                                     submitted_at=datetime.fromisoformat(r["submitted_at"]) if r.get("submitted_at") else None))
            inserted += 1
        if errors:
            db.rollback()
            return {"ok": False, "inserted": 0, "errors": errors, "file_sha256": hashlib.sha256(raw).hexdigest()}
        db.commit()
    return {"ok": True, "inserted": inserted, "rows": len(rows), "file_sha256": hashlib.sha256(raw).hexdigest()}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1]), indent=2))
