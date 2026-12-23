"""Shared analyze -> validate -> commit steps, used by live tutoring and by research replay."""
from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.graph.repository import GraphRepository

from .evidence_analyzer import AnalyzerInput, AnalyzerSuccess, DialogueTurn, EvidenceAnalyzer
from .evidence_validator import GateContext, validate_observations
from .learner_snapshot import LearnerSnapshot
from .learner_state_manager import CommitResult, LearnerStateService
from .strategy_selector import QueryAnalysis

DIALOGUE_EXCHANGES = 3   # PDF D14: start with three relevant exchanges plus the current opportunity


def local(qid: str) -> str:
    return qid.split(":", 1)[1]


def select_dialogue(previous: Sequence[DialogueTurn], opportunity_turns: Sequence[DialogueTurn] = ()) -> list[DialogueTurn]:
    """Last three exchanges (6 turns) plus any earlier turns of the current opportunity, in order."""
    window = list(previous[-2 * DIALOGUE_EXCHANGES:])
    extra = [t for t in opportunity_turns if t not in window]
    return extra + window


def unresolved_local(snapshot: LearnerSnapshot) -> list[str]:
    return sorted(local(x.misconception_id) for x in snapshot.misconceptions if x.status in ("CANDIDATE", "ACTIVE"))


def gate_context(graph: GraphRepository, domain_id: str, student_message: str, preceding_tutor: str | None,
                 opportunity_ref: str | None) -> GateContext:
    concepts = graph.list_concepts(domain_id)
    mis = {mm.local_id: c.local_id for c in concepts for mm in graph.misconceptions_for(c.id)}
    return GateContext(domain_id=domain_id, student_message=student_message, preceding_tutor_message=preceding_tutor,
                       concept_ids=frozenset(c.local_id for c in concepts), misconception_concepts=mis,
                       opportunity_ref=opportunity_ref)


async def analyze_turn(analyzer: EvidenceAnalyzer, domain_id: str, message: str, dialogue: list[DialogueTurn],
                       current_task: str | None, snapshot: LearnerSnapshot, observable_assistance: str | None = None):
    return await analyzer.analyze(AnalyzerInput(domain_id=domain_id, student_message=message, preceding_dialogue=dialogue,
                                                current_task=current_task, observable_assistance=observable_assistance,
                                                unresolved_misconceptions=unresolved_local(snapshot)))


def commit_analysis(db: Session, graph: GraphRepository, success: AnalyzerSuccess, *, student_id: uuid.UUID,
                    domain_id: str, message: str, preceding_tutor: str | None, message_id: uuid.UUID | None,
                    opportunity_id: uuid.UUID | None, analyzer_run_id: uuid.UUID | None,
                    policy_version: str = "v1") -> CommitResult:
    ctx = gate_context(graph, domain_id, message, preceding_tutor, str(opportunity_id) if opportunity_id else None)
    decisions = validate_observations(success.output.observations, ctx)
    return LearnerStateService(db, policy_version).commit_turn(
        student_id=student_id, domain_id=domain_id, message_id=message_id, opportunity_id=opportunity_id,
        decisions=decisions, analyzer_run_id=analyzer_run_id, unclassified=success.output.unclassified_misconceptions,
        commit=False)


def query_analysis_from(success: AnalyzerSuccess | None, graph: GraphRepository, domain_id: str) -> QueryAnalysis:
    if success is None:
        return QueryAnalysis(None, (), "unavailable")
    targets = []
    for t in success.output.target_concept_ids:
        qid = f"{domain_id}:{t}"
        if graph.get_concept(qid) is not None and qid not in targets:
            targets.append(qid)
    return QueryAnalysis(success.output.intent.value, tuple(targets), "analyzer")
