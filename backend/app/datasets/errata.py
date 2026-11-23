"""Read-only errata overlay. Never mutates loaded scenarios."""
from __future__ import annotations

import json
from pathlib import Path


def load_errata(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for entry in data["entries"]:
        for key in ("id", "scenario_id", "field", "original_value", "analysis_rule", "status"):
            if key not in entry:
                raise ValueError(f"errata entry missing {key}: {entry}")
    return data


def errata_for(errata: dict, scenario_id: str) -> list[dict]:
    return [e for e in errata["entries"] if e["scenario_id"] == scenario_id]
