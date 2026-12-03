"""Research replay of a FIXED history into an isolated experimental learner (PDF D15).

- Only experimental learners (`students.is_experimental = true`, never linked to a user) can be
  replayed into, so replay cannot modify a real student account.
- Each historical student turn is analysed with the preceding dialogue, validated and committed
  with the dataset's candidate opportunity grouping (FIXTURE_CANDIDATE, unadjudicated).
- `analyze_final_query` analyses the final query for intent/target only and NEVER commits its
  evidence, so B3's pre-query state is built from history alone. The final-query observations are
  returned for separate evaluation.
- Inputs are history turns and the final text only: no Scenario object, so no design metadata.
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app import models as m
from app.providers.exceptions import is_transport_error
from app.graph.repository import GraphRepository

from . import opportunity_manager as om
from .evidence_analyzer import AnalyzerSuccess, DialogueTurn, EvidenceAnalyzer
from .evidence_pipeline import analyze_turn, commit_analysis, query_analysis_from, select_dialogue
from .learner_snapshot import LearnerSnapshot, load_snapshot, state_record
from .run_recorder import record_run
from .strategy_selector import QueryAnalysis


class ReplayIsolationError(RuntimeError):
    pass


@dataclass(frozen=True)
class HistoryTurn:
    ref: str                 # dataset turn id (kept server-side only; never rendered into a prompt)
    session: str
    role: str
    content: str
    opportunity_ref: str | None = None


@dataclass
class ReplayTrace:
    analyzed_turns: int = 0
    failed_turns: list[str] = field(default_factory=list)
    transport_failed_turns: list[str] = field(default_factory=list)   # D-070
    evidence_ids: list[str] = field(default_factory=list)
    analyzer_run_ids: list[str] = field(default_factory=list)
    turn_states: list[dict] = field(default_factory=list)   # [{"turn": ref, "state": state_record}]

    def as_dict(self) -> dict:
        return {"analyzed_turns": self.analyzed_turns, "failed_turns": self.failed_turns,
                "transport_failed_turns": self.transport_failed_turns,
                "evidence_ids": self.evidence_ids, "analyzer_run_ids": self.analyzer_run_ids,
                "turn_states": self.turn_states}


def new_experimental_learner(db: Session, domain_id: str, label: str) -> m.Student:
    st = m.Student(pseudonym=f"EXP-{label}-{uuid.uuid4().hex[:10]}", is_experimental=True)
    db.add(st)
    db.flush()
    return st


async def replay_history(db: Session, graph: GraphRepository, analyzer: EvidenceAnalyzer, *, student_id: uuid.UUID,
                         domain_id: str, history: Sequence[HistoryTurn], scenario_ref: str,
                         policy_version: str = "v1", experiment_run_id: uuid.UUID | None = None) -> ReplayTrace:
    st = db.get(m.Student, student_id)
    if st is None or not st.is_experimental or st.user_id is not None:
        raise ReplayIsolationError("replay is only allowed into experimental learners")
    trace = ReplayTrace()
    sessions: dict[str, uuid.UUID] = {}
    seen: list[DialogueTurn] = []
    last_tutor: str | None = None
    for turn in history:
        if turn.session not in sessions:
            s = m.Session(student_id=student_id, domain_id=domain_id, title="replay")
            db.add(s)
            db.flush()
            sessions[turn.session] = s.id
        msg, _ = om.record_message(db, sessions[turn.session], turn.role, turn.content)
        if turn.role == "assistant":
            seen.append(DialogueTurn("assistant", turn.content))
            last_tutor = turn.content
            continue
        snapshot = load_snapshot(db, student_id, domain_id)
        res = await analyze_turn(analyzer, domain_id, turn.content, select_dialogue(seen), None, snapshot)
        run = record_run(db, purpose="ANALYZER", provider=analyzer.provider.name, model=analyzer.model,
                         composed=res.composed, prompts=[res.prompt], student_id=student_id,
                         session_id=sessions[turn.session], message_id=msg.id,
                         result=getattr(res, "result", None), error=getattr(res, "error", None),
                         parsed=res.output.model_dump(mode="json") if isinstance(res, AnalyzerSuccess) else None,
                         experiment_run_id=experiment_run_id)
        trace.analyzer_run_ids.append(str(run.id))
        if isinstance(res, AnalyzerSuccess):
            opp = om.fixture_opportunity(db, student_id=student_id, domain_id=domain_id,
                                         session_id=sessions[turn.session],
                                         candidate_ref=turn.opportunity_ref or turn.ref, scenario_id=scenario_ref)
            cr = commit_analysis(db, graph, res, student_id=student_id, domain_id=domain_id, message=turn.content,
                                 preceding_tutor=last_tutor, message_id=msg.id, opportunity_id=opp.id,
                                 analyzer_run_id=run.id, policy_version=policy_version)
            trace.evidence_ids.extend(str(i) for i in cr.evidence_ids)
            trace.analyzed_turns += 1
        else:
            trace.failed_turns.append(turn.ref)   # previous state kept (PDF D14)
            if is_transport_error(getattr(res, "error", None)):
                trace.transport_failed_turns.append(turn.ref)
        db.commit()
        trace.turn_states.append({"turn": turn.ref, "state": state_record(load_snapshot(db, student_id, domain_id))})
        seen.append(DialogueTurn("student", turn.content))
    return trace


@dataclass
class FinalQueryAnalysis:
    query: QueryAnalysis
    observations: list[dict]          # for SEPARATE evaluation only; never committed
    run_id: uuid.UUID
    snapshot_before: LearnerSnapshot
    error: object | None = None       # D-070: provider error, if the analysis call failed


async def analyze_final_query(db: Session, graph: GraphRepository, analyzer: EvidenceAnalyzer, *,
                              student_id: uuid.UUID, domain_id: str, history: Sequence[HistoryTurn],
                              final_text: str, experiment_run_id: uuid.UUID | None = None) -> FinalQueryAnalysis:
    snapshot = load_snapshot(db, student_id, domain_id)
    dialogue = select_dialogue([DialogueTurn(t.role, t.content) for t in history])
    res = await analyze_turn(analyzer, domain_id, final_text, dialogue, None, snapshot)
    ok = isinstance(res, AnalyzerSuccess)
    run = record_run(db, purpose="ANALYZER", provider=analyzer.provider.name, model=analyzer.model,
                     composed={**res.composed, "final_query_analysis": True, "committed": False},
                     prompts=[res.prompt], student_id=student_id, result=getattr(res, "result", None),
                     error=getattr(res, "error", None), parsed=res.output.model_dump(mode="json") if ok else None,
                     experiment_run_id=experiment_run_id)
    db.commit()
    return FinalQueryAnalysis(query_analysis_from(res if ok else None, graph, domain_id),
                              [o.model_dump(mode="json") for o in res.output.observations] if ok else [],
                              run.id, snapshot, getattr(res, "error", None))
