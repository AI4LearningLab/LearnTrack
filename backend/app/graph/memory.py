"""In-memory GraphRepository. Same semantics as the Neo4j implementation."""
from __future__ import annotations

from collections.abc import Callable

from app.datasets.schemas import DomainPack

from .repository import (
    ConceptNode,
    GraphCounts,
    GraphRepository,
    MisconceptionNode,
    PrerequisiteEdge,
    PrerequisitePath,
)


def enumerate_paths(
    incoming: Callable[[str], list[PrerequisiteEdge]], target: str, max_depth: int
) -> list[PrerequisitePath]:
    out: list[PrerequisitePath] = []

    def walk(node: str, via: tuple[str, ...], scopes: tuple[str, ...], seen: frozenset[str]) -> None:
        if len(scopes) >= max_depth:
            return
        for e in incoming(node):
            if e.source in seen:
                continue
            new_scopes = (e.scope,) + scopes
            out.append(PrerequisitePath(e.source, len(new_scopes), via, new_scopes))
            walk(e.source, (e.source,) + via, new_scopes, seen | {e.source})

    walk(target, (), (), frozenset({target}))
    return out


def select_shortest(paths: list[PrerequisitePath]) -> list[PrerequisitePath]:
    best: dict[str, PrerequisitePath] = {}
    for p in paths:
        cur = best.get(p.prerequisite)
        if cur is None or (p.hops, p.via, p.scopes) < (cur.hops, cur.via, cur.scopes):
            best[p.prerequisite] = p
    return sorted(best.values(), key=lambda p: (p.hops, p.prerequisite))


class InMemoryGraphRepository(GraphRepository):
    def __init__(self) -> None:
        self._domains: dict[str, dict] = {}
        self._topics: dict[str, str] = {}  # qualified topic id -> domain
        self._concepts: dict[str, ConceptNode] = {}
        self._misconceptions: dict[str, MisconceptionNode] = {}
        self._edges: dict[tuple[str, str, str], PrerequisiteEdge] = {}

    def import_domain(self, pack: DomainPack, checksum: str) -> None:
        d = pack.domain
        self._domains[d.id] = {"id": d.id, "name": d.name, "graph_version": d.graph_version, "checksum": checksum}
        for t in pack.topics:
            self._topics[pack.qid(t.id)] = d.id
        for k in pack.concepts:
            self._concepts[pack.qid(k.id)] = ConceptNode(
                id=pack.qid(k.id), local_id=k.id, domain_id=d.id, topic_id=pack.qid(k.topic_id),
                name=k.name, learning_objective=k.learning_objective, review_status=k.review_status,
                graph_version=k.graph_version,
            )
        for m in pack.misconceptions:
            self._misconceptions[pack.qid(m.id)] = MisconceptionNode(
                id=pack.qid(m.id), local_id=m.id, concept_id=pack.qid(m.concept_id), claim=m.claim,
                correction=m.correction, review_status=m.review_status,
            )
        for e in pack.relationships:
            if e.type != "PREREQUISITE_OF":
                continue
            edge = PrerequisiteEdge(pack.qid(e.source), pack.qid(e.target), e.scope, e.reason, e.review_status)
            self._edges[(edge.source, edge.target, edge.scope)] = edge

    def counts(self, domain_id: str) -> GraphCounts:
        pre = f"{domain_id}:"
        return GraphCounts(
            domains=1 if domain_id in self._domains else 0,
            topics=sum(1 for d in self._topics.values() if d == domain_id),
            concepts=sum(1 for k in self._concepts if k.startswith(pre)),
            misconceptions=sum(1 for m in self._misconceptions if m.startswith(pre)),
            prerequisite_edges=sum(1 for e in self._edges.values() if e.target.startswith(pre)),
        )

    def domain_info(self, domain_id: str) -> dict | None:
        return self._domains.get(domain_id)

    def get_concept(self, concept_id: str) -> ConceptNode | None:
        return self._concepts.get(concept_id)

    def list_concepts(self, domain_id: str, topic_id: str | None = None) -> list[ConceptNode]:
        return sorted(
            (c for c in self._concepts.values() if c.domain_id == domain_id and (topic_id is None or c.topic_id == topic_id)),
            key=lambda c: c.id,
        )

    def misconceptions_for(self, concept_id: str) -> list[MisconceptionNode]:
        return sorted((m for m in self._misconceptions.values() if m.concept_id == concept_id), key=lambda m: m.id)

    def direct_prerequisites(self, concept_id: str, scope: str | None = None) -> list[PrerequisiteEdge]:
        return sorted(
            (e for e in self._edges.values() if e.target == concept_id and (scope is None or e.scope == scope)),
            key=lambda e: (e.source, e.scope),
        )

    def prerequisite_paths(self, concept_id: str, max_depth: int) -> list[PrerequisitePath]:
        # Enumerate simple backward paths up to max_depth; keep, per prerequisite, the path with
        # the fewest hops, ties broken by the lexicographically smallest (via, scopes). The Neo4j
        # implementation applies the same selection rule to its variable-length match.
        candidates = enumerate_paths(self.direct_prerequisites, concept_id, max_depth)
        return select_shortest(candidates)

    def all_prerequisite_edges(self, domain_id: str) -> list[PrerequisiteEdge]:
        pre = f"{domain_id}:"
        return sorted((e for e in self._edges.values() if e.target.startswith(pre)), key=lambda e: (e.source, e.target))

    def clear_domain(self, domain_id: str) -> None:
        pre = f"{domain_id}:"
        self._domains.pop(domain_id, None)
        self._topics = {k: v for k, v in self._topics.items() if v != domain_id}
        self._concepts = {k: v for k, v in self._concepts.items() if not k.startswith(pre)}
        self._misconceptions = {k: v for k, v in self._misconceptions.items() if not k.startswith(pre)}
        self._edges = {k: v for k, v in self._edges.items() if not v.target.startswith(pre)}
