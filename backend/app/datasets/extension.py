"""Synthetic extension pack (long-history and dev-variant splits; Stage 5, protocol v1.0.1).

Loads `datasets/v1_1_extension/*_scenarios.json`, validates them against the authoring protocol and
the v1 catalogue, checks for contamination against the held-out v1 dialogues, and imports them as a
separate synthetic dataset version. The author-intent files are never loaded here.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m

from .loader import LoadedPack, manifest_checksum, sha256_file
from .schemas import Turn, _Strict

EXT_FILES = {"long_history": "long_history_scenarios.json", "dev_variant": "dev_variant_scenarios.json"}
EXT_DATASET_NAME = "learntrack-ext"
EXT_DATASET_VERSION = "1.1-draft"
NGRAM = 8
LIMITS = {"long_history": (15, 40), "dev_variant": (6, 12)}
MIN_SCENARIOS = {"long_history": 12, "dev_variant": 1}


class ExtScenario(_Strict):
    id: str
    split: Literal["long_history", "dev_variant"]
    category: str
    target_concept: str
    history: list[Turn]
    final: Turn
    assessment_mode: str
    provenance: str
    review_status: str
    protocol_version: str
    derived_from: str | None = None
    variant_kind: Literal["paraphrase", "concept_transfer", "distractor_added"] | None = None


@dataclass(frozen=True)
class ExtensionPack:
    root: Path
    scenarios: dict[str, list[ExtScenario]]
    file_hashes: dict[str, str]

    @property
    def checksum(self) -> str:
        return manifest_checksum(self.file_hashes)


@dataclass
class ExtReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def load_extension(root: str | Path) -> ExtensionPack:
    root = Path(root)
    scen, hashes = {}, {}
    for split, name in EXT_FILES.items():
        p = root / name
        hashes[name] = sha256_file(p)
        scen[split] = [ExtScenario.model_validate(s) for s in json.loads(p.read_text(encoding="utf-8"))["scenarios"]]
    return ExtensionPack(root, scen, hashes)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _ngrams(text: str, n: int = NGRAM) -> set[tuple[str, ...]]:
    t = _tokens(text)
    return {tuple(t[i:i + n]) for i in range(len(t) - n + 1)}


def validate_extension(ext: ExtensionPack, base: LoadedPack) -> ExtReport:
    rep = ExtReport()
    concepts = {k.id for k in base.domain_pack.concepts}
    dev_ids = {s.id for s in base.scenarios["development"]}
    heldout_ngrams: set = set()
    for split in ("evaluation", "challenge"):
        for s in base.scenarios[split]:
            for t in [*s.history, s.final]:
                heldout_ngrams |= _ngrams(t.content)
    seen_ids: set[str] = set(dev_ids) | {s.id for sp in base.scenarios.values() for s in sp}
    for split, items in ext.scenarios.items():
        lo, hi = LIMITS[split]
        if len(items) < MIN_SCENARIOS[split]:
            rep.errors.append(f"{split}: {len(items)} scenarios, need at least {MIN_SCENARIOS[split]}")
        for s in items:
            where = f"{split}/{s.id}"
            if s.split != split:
                rep.errors.append(f"{where}: split field is {s.split}")
            if s.id in seen_ids:
                rep.errors.append(f"{where}: duplicate scenario id")
            seen_ids.add(s.id)
            if not lo <= len(s.history) <= hi:
                rep.errors.append(f"{where}: {len(s.history)} history messages, protocol requires {lo}-{hi}")
            if s.target_concept not in concepts:
                rep.errors.append(f"{where}: unknown target concept {s.target_concept}")
            if "synthetic" not in s.provenance.lower() or "not actual learner records" not in s.provenance:
                rep.errors.append(f"{where}: provenance must state synthetic, not actual learner records")
            if s.review_status != "PENDING":
                rep.errors.append(f"{where}: review_status must stay PENDING until educator review")
            sessions = []
            for t in s.history:
                if not sessions or sessions[-1][0] != t.session:
                    sessions.append((t.session, []))
                sessions[-1][1].append(t)
            if split == "long_history" and len(sessions) < 3:
                rep.errors.append(f"{where}: {len(sessions)} sessions, need at least 3")
            if len({x for x, _ in sessions}) != len(sessions):
                rep.errors.append(f"{where}: a session appears in two separate blocks")
            for sess, turns in sessions:
                roles = [t.role for t in turns]
                if any(roles[i] == roles[i + 1] for i in range(len(roles) - 1)) or roles[0] != "assistant":
                    rep.errors.append(f"{where}/{sess}: turns must alternate, tutor first")
            opps = [t.opportunity_id for t in s.history if t.role == "student"]
            if None in opps or len(opps) != len(set(opps)):
                rep.errors.append(f"{where}: every student turn needs a unique opportunity_id")
            if any(t.role == "assistant" and t.opportunity_id for t in s.history):
                rep.errors.append(f"{where}: tutor turns must not carry opportunity ids")
            ids = [t.id for t in s.history] + [s.final.id]
            if len(ids) != len(set(ids)):
                rep.errors.append(f"{where}: duplicate turn ids")
            if s.final.role != "student" or s.final.session in {x for x, _ in sessions}:
                rep.errors.append(f"{where}: final must be a student turn in a new session")
            if split == "dev_variant":
                if s.derived_from not in dev_ids or s.variant_kind is None:
                    rep.errors.append(f"{where}: dev variants must name a development source and a variant kind")
            elif s.derived_from is not None:
                rep.errors.append(f"{where}: long-history scenarios are not derived from v1 scenarios")
            for t in [*s.history, s.final]:
                shared = _ngrams(t.content) & heldout_ngrams
                if shared:
                    rep.errors.append(f"{where}/{t.id}: shares an {NGRAM}-gram with a held-out v1 dialogue "
                                      f"({' '.join(next(iter(shared)))})")
    lh = ext.scenarios.get("long_history", [])
    rep.stats = {"long_history": len(lh), "dev_variant": len(ext.scenarios.get("dev_variant", [])),
                 "long_history_messages": [len(s.history) for s in lh],
                 "categories": sorted({s.category for s in lh})}
    return rep


def import_extension(session: Session, ext: ExtensionPack, base: LoadedPack) -> m.DatasetVersion:
    """Idempotent import as a separate synthetic dataset version. Refuses invalid packs."""
    rep = validate_extension(ext, base)
    if not rep.ok:
        raise ValueError("extension validation failed: " + "; ".join(rep.errors[:5]))
    ds = session.scalar(select(m.DatasetVersion).where(m.DatasetVersion.name == EXT_DATASET_NAME,
                                                       m.DatasetVersion.version == EXT_DATASET_VERSION,
                                                       m.DatasetVersion.checksum == ext.checksum))
    if ds is not None:
        return ds
    ds = m.DatasetVersion(name=EXT_DATASET_NAME, version=EXT_DATASET_VERSION, checksum=ext.checksum,
                          file_manifest=ext.file_hashes, errata_version=None, is_synthetic=True)
    session.add(ds)
    session.flush()
    for split, items in ext.scenarios.items():
        for s in items:
            row = m.Scenario(dataset_version_id=ds.id, scenario_id=s.id, split=split, assessment_mode=s.assessment_mode,
                             history=[t.model_dump() for t in s.history], final=s.final.model_dump())
            session.add(row)
            session.flush()
            session.add(m.ScenarioMetadata(scenario_pk=row.id, category=s.category,
                                           target_concept=base.domain_pack.qid(s.target_concept),
                                           provenance=s.provenance, review_status=s.review_status))
    session.commit()
    return ds
