"""Idempotent import of a validated pack into PostgreSQL (domain ID mirror + scenarios).

Refuses to import a pack that fails validation. Scenario dialogue and design metadata go to
separate tables (`scenarios` vs `scenario_metadata`) so prompt-building code can never read
category/target by accident.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import models as m

from .loader import LoadedPack
from .validator import validate_pack


class ImportRefused(Exception):
    pass


@dataclass
class ImportSummary:
    domain_version_created: bool
    dataset_version_created: bool
    concepts: int
    misconceptions: int
    scenarios: int
    dataset_version_id: str


def import_pack(
    session: Session,
    loaded: LoadedPack,
    *,
    dataset_name: str = "learntrack-v1",
    dataset_version: str = "1.0",
    errata_version: str | None = None,
) -> ImportSummary:
    report = validate_pack(loaded)
    if not report.ok:
        raise ImportRefused("validation failed: " + "; ".join(report.errors))
    pack = loaded.domain_pack
    d = pack.domain

    session.execute(insert(m.Domain).values(id=d.id, name=d.name).on_conflict_do_update(index_elements=["id"], set_={"name": d.name}))
    dv_exists = session.scalar(
        select(m.DomainVersion.id).where(
            m.DomainVersion.domain_id == d.id,
            m.DomainVersion.graph_version == d.graph_version,
            m.DomainVersion.checksum == loaded.domain_checksum,
        )
    )
    if dv_exists is None:
        session.add(m.DomainVersion(domain_id=d.id, graph_version=d.graph_version,
                                    checksum=loaded.domain_checksum, file_manifest=loaded.domain_file_hashes))
    for k in pack.concepts:
        session.execute(
            insert(m.DomainConcept)
            .values(id=pack.qid(k.id), domain_id=d.id, local_id=k.id, graph_version=k.graph_version)
            .on_conflict_do_update(index_elements=["id"], set_={"graph_version": k.graph_version})
        )
    for mc in pack.misconceptions:
        session.execute(
            insert(m.DomainMisconception)
            .values(id=pack.qid(mc.id), domain_id=d.id, concept_id=pack.qid(mc.concept_id), local_id=mc.id)
            .on_conflict_do_nothing(index_elements=["id"])
        )

    ds = session.scalar(
        select(m.DatasetVersion).where(
            m.DatasetVersion.name == dataset_name,
            m.DatasetVersion.version == dataset_version,
            m.DatasetVersion.checksum == loaded.scenario_checksum,
        )
    )
    created = ds is None
    n_scen = 0
    if created:
        ds = m.DatasetVersion(name=dataset_name, version=dataset_version, checksum=loaded.scenario_checksum,
                              file_manifest=loaded.scenario_file_hashes, errata_version=errata_version, is_synthetic=True)
        session.add(ds)
        session.flush()
        for split, scenarios in loaded.scenarios.items():
            for s in scenarios:
                row = m.Scenario(
                    dataset_version_id=ds.id, scenario_id=s.id, split=split, assessment_mode=s.assessment_mode,
                    history=[t.model_dump() for t in s.history], final=s.final.model_dump(),
                )
                session.add(row)
                session.flush()
                session.add(m.ScenarioMetadata(scenario_pk=row.id, category=s.category, target_concept=pack.qid(s.target_concept),
                                               provenance=s.provenance, review_status=s.review_status))
                n_scen += 1
    session.commit()
    return ImportSummary(dv_exists is None, created, len(pack.concepts), len(pack.misconceptions), n_scen, str(ds.id))
