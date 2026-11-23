"""Loads the v1 pack from disk and computes checksums.

Checksum scheme (recorded in dataset_versions/domain_versions):
- per file: SHA-256 of the raw bytes;
- manifest: SHA-256 over the sorted lines "<filename>  <sha256>\n" of the files in that group.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .schemas import Domain, DomainPack, KnowledgeComponent, Misconception, Relationship, Scenario, Topic

DOMAIN_FILES = ("domains.json", "topics.json", "knowledge_components.json", "misconceptions.json", "relationships.json")
SCENARIO_FILES = {
    "development": "development_scenarios.json",
    "evaluation": "evaluation_scenarios.json",
    "challenge": "challenge_scenarios.json",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_checksum(file_hashes: dict[str, str]) -> str:
    lines = "".join(f"{name}  {digest}\n" for name, digest in sorted(file_hashes.items()))
    return hashlib.sha256(lines.encode()).hexdigest()


@dataclass(frozen=True)
class LoadedPack:
    root: Path
    domain_pack: DomainPack
    scenarios: dict[str, list[Scenario]]
    domain_file_hashes: dict[str, str]
    scenario_file_hashes: dict[str, str]

    @property
    def domain_checksum(self) -> str:
        return manifest_checksum(self.domain_file_hashes)

    @property
    def scenario_checksum(self) -> str:
        return manifest_checksum(self.scenario_file_hashes)


def _read(root: Path, name: str):
    return json.loads((root / name).read_text(encoding="utf-8"))


def load_raw(root: Path) -> dict[str, object]:
    """Raw JSON per file, used by the validator before typed parsing."""
    return {name: _read(root, name) for name in (*DOMAIN_FILES, *SCENARIO_FILES.values())}


def load_pack(root: str | Path) -> LoadedPack:
    root = Path(root)
    domains = [Domain(**d) for d in _read(root, "domains.json")]
    if len(domains) != 1:
        raise ValueError(f"expected exactly one domain per pack, found {len(domains)}")
    pack = DomainPack(
        domain=domains[0],
        topics=[Topic(**t) for t in _read(root, "topics.json")],
        concepts=[KnowledgeComponent(**k) for k in _read(root, "knowledge_components.json")],
        misconceptions=[Misconception(**m) for m in _read(root, "misconceptions.json")],
        relationships=[Relationship(**r) for r in _read(root, "relationships.json")],
    )
    scenarios = {split: [Scenario(**s) for s in _read(root, fname)] for split, fname in SCENARIO_FILES.items()}
    return LoadedPack(
        root=root,
        domain_pack=pack,
        scenarios=scenarios,
        domain_file_hashes={n: sha256_file(root / n) for n in DOMAIN_FILES},
        scenario_file_hashes={f: sha256_file(root / f) for f in SCENARIO_FILES.values()},
    )
