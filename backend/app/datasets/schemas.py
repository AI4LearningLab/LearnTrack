"""Typed views of the v1 pack files. Field names follow the supplied JSON exactly."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Domain(_Strict):
    id: str
    name: str
    graph_version: int


class Topic(_Strict):
    id: str
    domain_id: str
    name: str


class KnowledgeComponent(_Strict):
    id: str
    domain_id: str
    topic_id: str
    name: str
    learning_objective: str
    source_urls: list[str]
    review_status: str
    graph_version: int


class Misconception(_Strict):
    id: str
    concept_id: str
    claim: str
    correction: str
    review_status: str
    provenance: str
    source_urls: list[str]


class Relationship(_Strict):
    source: str
    target: str
    type: Literal["PREREQUISITE_OF", "SUPPORTS", "RELATED_TO"]
    scope: str
    reason: str
    source_urls: list[str]
    review_status: str


class Turn(_Strict):
    id: str
    session: str
    role: Literal["assistant", "student"]
    content: str
    opportunity_id: str | None = None


class Scenario(_Strict):
    """Full scenario. `category` and `target_concept` are design metadata and must never reach a prompt."""

    id: str
    split: Literal["development", "evaluation", "challenge"]
    category: str
    target_concept: str
    history: list[Turn]
    final: Turn
    assessment_mode: str
    provenance: str
    review_status: str


class DomainPack(_Strict):
    domain: Domain
    topics: list[Topic]
    concepts: list[KnowledgeComponent]
    misconceptions: list[Misconception]
    relationships: list[Relationship]

    def qid(self, local_id: str) -> str:
        """Domain-qualified identifier, e.g. DSA:P01 (DECISION_LOG D-006)."""
        return f"{self.domain.id}:{local_id}"
