"""GraphRepository: the only interface domain services use for the shared concept graph.

All identifiers are domain-qualified (e.g. "DSA:D11"); `local_id` keeps the pack ID.
Implementations: Neo4jGraphRepository (runtime default) and InMemoryGraphRepository (tests,
offline research replay). Both must pass tests/test_graph_contract.py.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.datasets.schemas import DomainPack


@dataclass(frozen=True)
class ConceptNode:
    id: str            # qualified, e.g. DSA:D11
    local_id: str      # e.g. D11
    domain_id: str
    topic_id: str      # qualified, e.g. DSA:SEARCHING
    name: str
    learning_objective: str
    review_status: str
    graph_version: int


@dataclass(frozen=True)
class MisconceptionNode:
    id: str
    local_id: str
    concept_id: str
    claim: str
    correction: str
    review_status: str


@dataclass(frozen=True)
class PrerequisiteEdge:
    source: str        # required concept (qualified)
    target: str        # dependent concept (qualified)
    scope: str
    reason: str
    review_status: str


@dataclass(frozen=True)
class PrerequisitePath:
    """A prerequisite reachable from a target in `hops` steps; `via` lists intermediate concepts."""

    prerequisite: str
    hops: int
    via: tuple[str, ...]
    scopes: tuple[str, ...]   # scope of each edge along the path, from prerequisite towards target


@dataclass(frozen=True)
class GraphCounts:
    domains: int
    topics: int
    concepts: int
    misconceptions: int
    prerequisite_edges: int


class GraphRepository(ABC):
    @abstractmethod
    def import_domain(self, pack: DomainPack, checksum: str) -> None:
        """Idempotent: re-importing the same pack must not duplicate anything."""

    @abstractmethod
    def counts(self, domain_id: str) -> GraphCounts: ...

    @abstractmethod
    def domain_info(self, domain_id: str) -> dict | None:
        """{'id', 'name', 'graph_version', 'checksum'} or None."""

    @abstractmethod
    def get_concept(self, concept_id: str) -> ConceptNode | None: ...

    @abstractmethod
    def list_concepts(self, domain_id: str, topic_id: str | None = None) -> list[ConceptNode]: ...

    @abstractmethod
    def misconceptions_for(self, concept_id: str) -> list[MisconceptionNode]: ...

    @abstractmethod
    def direct_prerequisites(self, concept_id: str, scope: str | None = None) -> list[PrerequisiteEdge]: ...

    @abstractmethod
    def prerequisite_paths(self, concept_id: str, max_depth: int) -> list[PrerequisitePath]:
        """All prerequisites within max_depth hops, shortest path per prerequisite, sorted by (hops, id)."""

    @abstractmethod
    def all_prerequisite_edges(self, domain_id: str) -> list[PrerequisiteEdge]: ...

    @abstractmethod
    def clear_domain(self, domain_id: str) -> None: ...
