from __future__ import annotations

import json

import pytest

from app.datasets.errata import errata_for, load_errata
from app.datasets.loader import load_pack, manifest_checksum, sha256_file
from app.datasets.validator import validate_pack
from tests.conftest import ERRATA, PACK


def _mutate(path, name, fn):
    data = json.loads((path / name).read_text(encoding="utf-8"))
    fn(data)
    (path / name).write_text(json.dumps(data), encoding="utf-8")


def test_supplied_pack_is_structurally_valid(loaded):
    report = validate_pack(loaded)
    assert report.ok, report.errors
    assert any("PENDING" in w for w in report.warnings)


def test_counts_match_spec(loaded):
    p = loaded.domain_pack
    assert (len(p.topics), len(p.concepts), len(p.misconceptions), len(p.relationships)) == (9, 20, 20, 18)
    assert {k: len(v) for k, v in loaded.scenarios.items()} == {"development": 8, "evaluation": 30, "challenge": 6}
    assert sum(t.role == "student" for s in loaded.scenarios["evaluation"] for t in s.history) == 90


def test_checksums_match_recorded_sha256sums(loaded):
    recorded = dict(
        reversed(line.split(maxsplit=1)) for line in (PACK.parent / "v1_original.SHA256SUMS").read_text(encoding="utf-8").splitlines()
    )
    for name, digest in {**loaded.domain_file_hashes, **loaded.scenario_file_hashes}.items():
        assert recorded[name] == digest


def test_manifest_checksum_is_order_independent_and_content_sensitive(pack_copy):
    a = load_pack(pack_copy)
    assert manifest_checksum(dict(reversed(list(a.domain_file_hashes.items())))) == a.domain_checksum
    _mutate(pack_copy, "knowledge_components.json", lambda d: d[0].update(name=d[0]["name"] + " "))
    assert load_pack(pack_copy).domain_checksum != a.domain_checksum
    assert load_pack(pack_copy).scenario_checksum == a.scenario_checksum


@pytest.mark.parametrize(
    "fname,mutation,expected",
    [
        ("relationships.json", lambda d: d.append({**d[0], "source": d[0]["target"], "target": d[0]["source"]}), "cycle"),
        ("relationships.json", lambda d: d[0].update(target="Z99"), "unknown endpoint"),
        ("relationships.json", lambda d: d.append(dict(d[0])), "duplicate relationships"),
        ("relationships.json", lambda d: d[0].update(source=d[0]["target"]), "self-loop"),
        ("knowledge_components.json", lambda d: d.append(dict(d[0])), "duplicate concept ids"),
        ("knowledge_components.json", lambda d: d[0].update(learning_objective="  "), "empty learning objective"),
        ("knowledge_components.json", lambda d: d[0].update(topic_id="NOPE"), "unknown topic"),
        ("knowledge_components.json", lambda d: d[0].update(source_urls=["http://insecure.example"]), "invalid source url"),
        ("knowledge_components.json", lambda d: d[0].update(review_status="DONE"), "invalid review_status"),
        ("misconceptions.json", lambda d: d[0].update(concept_id="X01"), "unknown concept"),
        ("evaluation_scenarios.json", lambda d: d[0].update(target_concept="X01"), "is not a concept"),
        ("evaluation_scenarios.json", lambda d: d[0].update(provenance="real learner"), "not marked synthetic"),
        ("evaluation_scenarios.json", lambda d: d.pop(), "expected 30"),
        ("evaluation_scenarios.json", lambda d: d[1]["history"][0].update(id=d[0]["history"][0]["id"]), "duplicate message ids"),
    ],
)
def test_validator_rejects_broken_packs(pack_copy, fname, mutation, expected):
    _mutate(pack_copy, fname, mutation)
    report = validate_pack(load_pack(pack_copy))
    assert not report.ok
    assert any(expected in e for e in report.errors), report.errors


def test_errata_overlay_does_not_mutate_v1(loaded):
    before = sha256_file(PACK / "evaluation_scenarios.json")
    errata = load_errata(ERRATA)
    (entry,) = errata_for(errata, "E19")
    assert entry["original_value"] == "D16" and entry["status"] == "PENDING_EDUCATOR_REVIEW"
    e19 = next(s for s in loaded.scenarios["evaluation"] if s.id == "E19")
    assert e19.target_concept == "D16"
    assert sha256_file(PACK / "evaluation_scenarios.json") == before
