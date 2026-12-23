"""Structural validation of a domain pack and scenario splits (product spec section 9 and 27).

Checks structure only. Passing does not mean the catalogue is educationally correct;
every item stays PENDING until educator review.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .loader import LoadedPack

ALLOWED_REVIEW_STATUS = {"PENDING", "APPROVED", "REJECTED", "REVISED"}
EXPECTED_SPLIT_SIZES = {"development": 8, "evaluation": 30, "challenge": 6}


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def find_cycle(nodes: set[str], edges: list[tuple[str, str]]) -> list[str] | None:
    graph: dict[str, list[str]] = defaultdict(list)
    for s, t in edges:
        graph[s].append(t)
    state: dict[str, int] = {}
    stack: list[str] = []

    def dfs(u: str) -> list[str] | None:
        state[u] = 1
        stack.append(u)
        for v in graph[u]:
            if state.get(v) == 1:
                return stack[stack.index(v):] + [v]
            if v not in state:
                found = dfs(v)
                if found:
                    return found
        state[u] = 2
        stack.pop()
        return None

    for n in sorted(nodes):
        if n not in state:
            found = dfs(n)
            if found:
                return found
    return None


def _valid_url(u: str) -> bool:
    p = urlparse(u)
    return p.scheme == "https" and bool(p.netloc)


def validate_pack(loaded: LoadedPack, *, expect_split_sizes: bool = True) -> ValidationReport:
    r = ValidationReport()
    pack = loaded.domain_pack
    dom = pack.domain.id

    def dupes(ids):
        return sorted(k for k, v in Counter(ids).items() if v > 1)

    topic_ids = [t.id for t in pack.topics]
    kc_ids = [k.id for k in pack.concepts]
    mc_ids = [m.id for m in pack.misconceptions]
    for label, ids in (("topic", topic_ids), ("concept", kc_ids), ("misconception", mc_ids)):
        if d := dupes(ids):
            r.errors.append(f"duplicate {label} ids: {d}")
    if d := sorted(set(kc_ids) & set(mc_ids) | set(kc_ids) & set(topic_ids)):
        r.errors.append(f"ids reused across node types: {d}")
    kcs, topics = set(kc_ids), set(topic_ids)

    for t in pack.topics:
        if t.domain_id != dom:
            r.errors.append(f"topic {t.id} has domain {t.domain_id}, expected {dom}")
    for k in pack.concepts:
        if k.domain_id != dom:
            r.errors.append(f"concept {k.id} has domain {k.domain_id}, expected {dom}")
        if k.topic_id not in topics:
            r.errors.append(f"concept {k.id} references unknown topic {k.topic_id}")
        if not k.learning_objective.strip():
            r.errors.append(f"concept {k.id} has an empty learning objective")
        if k.graph_version != pack.domain.graph_version:
            r.errors.append(f"concept {k.id} graph_version {k.graph_version} != domain {pack.domain.graph_version}")
    for m in pack.misconceptions:
        if m.concept_id not in kcs:
            r.errors.append(f"misconception {m.id} references unknown concept {m.concept_id}")
        if not m.claim.strip() or not m.correction.strip():
            r.errors.append(f"misconception {m.id} has an empty claim or correction")

    items = [("concept", k.id, k.source_urls, k.review_status) for k in pack.concepts]
    items += [("misconception", m.id, m.source_urls, m.review_status) for m in pack.misconceptions]
    items += [("edge", f"{e.source}->{e.target}", e.source_urls, e.review_status) for e in pack.relationships]
    for kind, ident, urls, status in items:
        if status not in ALLOWED_REVIEW_STATUS:
            r.errors.append(f"{kind} {ident} has invalid review_status {status!r}")
        if not urls:
            r.errors.append(f"{kind} {ident} has no source_urls")
        for u in urls:
            if not _valid_url(u):
                r.errors.append(f"{kind} {ident} has invalid source url {u!r}")
    pending = sum(1 for *_, s in items if s == "PENDING")
    if pending:
        r.warnings.append(f"{pending} catalogue items are PENDING educator review")

    mandatory = [e for e in pack.relationships if e.type == "PREREQUISITE_OF"]
    for e in pack.relationships:
        if e.source not in kcs or e.target not in kcs:
            r.errors.append(f"edge {e.source}->{e.target} has an unknown endpoint")
        if e.source == e.target:
            r.errors.append(f"self-loop on {e.source}")
    if d := dupes([(e.source, e.target, e.type) for e in pack.relationships]):
        r.errors.append(f"duplicate relationships: {d}")
    cycle = find_cycle(kcs, [(e.source, e.target) for e in mandatory if e.source in kcs and e.target in kcs])
    if cycle:
        r.errors.append(f"cycle in mandatory prerequisites: {' -> '.join(cycle)}")

    # Scenarios
    all_ids: list[str] = []
    msg_ids: list[str] = []
    for split, scenarios in loaded.scenarios.items():
        if expect_split_sizes and len(scenarios) != EXPECTED_SPLIT_SIZES[split]:
            r.errors.append(f"split {split} has {len(scenarios)} scenarios, expected {EXPECTED_SPLIT_SIZES[split]}")
        for s in scenarios:
            all_ids.append(s.id)
            if s.split != split:
                r.errors.append(f"scenario {s.id} declares split {s.split} but is in {split} file")
            if s.target_concept not in kcs:
                r.errors.append(f"scenario {s.id} target {s.target_concept} is not a concept")
            if "synthetic" not in s.provenance.lower():
                r.errors.append(f"scenario {s.id} is not marked synthetic")
            for i, t in enumerate(s.history):
                expected = "assistant" if i % 2 == 0 else "student"
                if t.role != expected:
                    r.errors.append(f"scenario {s.id} turn {t.id}: expected {expected}, got {t.role}")
                if t.role == "student" and not t.opportunity_id:
                    r.errors.append(f"scenario {s.id} student turn {t.id} has no candidate opportunity id")
            if s.final.role != "student":
                r.errors.append(f"scenario {s.id} final query is not a student turn")
            msg_ids += [t.id for t in s.history] + [s.final.id]
    if d := dupes(all_ids):
        r.errors.append(f"duplicate scenario ids: {d}")
    if d := dupes(msg_ids):
        r.errors.append(f"duplicate message ids: {d}")
    return r
