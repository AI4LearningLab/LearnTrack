"""Live tutoring turn (PDF runtime order 1-8) with the fallbacks required by D14 / product spec 20.

1 persist message  2 analyse  3 validate  4 commit state  5 prerequisite reasoning
6 strategy + composition  7 tutor call  8 persist response, decision and trace.

Fallbacks (each recorded in the tutor run trace and `fallback_used`):
- analysis_failed:    previous state kept, no evidence committed; general tutoring (no learner block,
                      GUIDED_PRACTICE). The analyzer failure itself is stored as a tutor_runs row.
- graph_unavailable:  prerequisite reasoning skipped; state block built without prerequisites.
- state_commit_failed: transaction rolled back (nothing partial); continue as analysis_failed.
- tutor_failed:       committed evidence is KEPT; the turn reports TUTOR_FAILED and `retry_tutor`
                      regenerates from the stored query analysis without re-applying evidence.
No canned or fake tutor response is ever returned.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import models as m
from app.graph.repository import GraphRepository
from app.providers.base import LLMProvider
from app.providers.exceptions import ProviderError

from . import opportunity_manager as om
from .evidence_analyzer import AnalyzerSuccess, DialogueTurn, EvidenceAnalyzer
from .evidence_pipeline import analyze_turn, commit_analysis, query_analysis_from, select_dialogue
from .learner_snapshot import LearnerSnapshot, load_snapshot
from .run_recorder import record_run
from .strategy_selector import TASK_POSING, QueryAnalysis, StrategyDecision, select_strategy
from .tutor_context import PromptSet, TutorConfig, build_live, build_relevant_state, compose


@dataclass
class TurnOutcome:
    status: str                       # OK | TUTOR_FAILED | DUPLICATE
    student_message_id: uuid.UUID
    reply: str | None = None
    reply_message_id: uuid.UUID | None = None
    tutor_run_id: uuid.UUID | None = None
    decision: StrategyDecision | None = None
    fallbacks: list[str] = field(default_factory=list)
    evidence_ids: list[uuid.UUID] = field(default_factory=list)


class TutoringPipeline:
    def __init__(self, session_factory: sessionmaker, graph: GraphRepository, analyzer: EvidenceAnalyzer,
                 tutor: LLMProvider, tutor_cfg: TutorConfig, prompts: PromptSet | None = None,
                 max_depth: int = 2, policy_version: str = "v1"):
        self.sf, self.graph, self.analyzer, self.tutor, self.cfg = session_factory, graph, analyzer, tutor, tutor_cfg
        self.prompts = prompts or PromptSet.load()
        self.max_depth, self.policy_version = max_depth, policy_version

    # ------------------------------------------------------------------ main entry
    async def handle(self, *, student_id: uuid.UUID, session_id: uuid.UUID, domain_id: str, text: str,
                     client_request_id: str | None = None) -> TurnOutcome:
        fallbacks: list[str] = []
        with self.sf() as db:
            msg, created = om.record_message(db, session_id, "student", text, client_request_id)
            db.commit()
            msg_id = msg.id
            if not created:
                return TurnOutcome("DUPLICATE", msg_id)   # never analyse or count the same request twice
            history = self._history(db, session_id, before_seq=msg.seq)
            open_opp = om._open(db, session_id)
            current_task = open_opp.task_text if open_opp is not None else None
            snapshot = load_snapshot(db, student_id, domain_id)

        res = await analyze_turn(self.analyzer, domain_id, text, select_dialogue(history), current_task, snapshot)
        success = res if isinstance(res, AnalyzerSuccess) else None
        evidence_ids: list[uuid.UUID] = []
        with self.sf() as db:
            run = record_run(db, purpose="ANALYZER", provider=self.analyzer.provider.name, model=self.analyzer.model,
                             composed=res.composed, prompts=[res.prompt], student_id=student_id, session_id=session_id,
                             message_id=msg_id, result=getattr(res, "result", None), error=getattr(res, "error", None),
                             parsed=success.output.model_dump(mode="json") if success else None,
                             fallback_used=success is None)
            db.commit()
            run_id = run.id
        if success is None:
            fallbacks.append("analysis_failed")
        else:
            try:
                with self.sf() as db:
                    opp = om.resolve_for_student_turn(db, student_id=student_id, domain_id=domain_id,
                                                      session_id=session_id, message_id=msg_id,
                                                      starts_new_task=success.output.starts_new_task,
                                                      analyzer_run_id=run_id)
                    preceding_tutor = next((t.content for t in reversed(history) if t.role == "assistant"), None)
                    cr = commit_analysis(db, self.graph, success, student_id=student_id, domain_id=domain_id,
                                         message=text, preceding_tutor=preceding_tutor, message_id=msg_id,
                                         opportunity_id=opp.id, analyzer_run_id=run_id,
                                         policy_version=self.policy_version)
                    db.commit()
                    evidence_ids = cr.evidence_ids
            except Exception:
                fallbacks.append("state_commit_failed")
                success = None
        try:
            query = query_analysis_from(success, self.graph, domain_id)
        except Exception:
            fallbacks.append("graph_unavailable")
            query = QueryAnalysis(success.output.intent.value if success else None, (), "analyzer")
        return await self._tutor(student_id, session_id, domain_id, msg_id, text, query, fallbacks, evidence_ids)

    async def retry_tutor(self, *, student_id: uuid.UUID, session_id: uuid.UUID, domain_id: str,
                          student_message_id: uuid.UUID) -> TurnOutcome:
        """Regenerate the tutor reply after a tutor failure. Evidence is NOT re-analysed or re-applied."""
        with self.sf() as db:
            msg = db.get(m.Message, student_message_id)
            run = db.scalar(select(m.TutorRun).where(m.TutorRun.message_id == student_message_id,
                                                     m.TutorRun.purpose == "ANALYZER")
                            .order_by(m.TutorRun.created_at.desc()).limit(1))
            text = msg.content
            query = QueryAnalysis(None, (), "unavailable")
            fallbacks = ["retry"]
            if run is not None and run.parsed_output is not None:
                from .evidence_schemas import AnalyzerOutput
                out = AnalyzerOutput.model_validate(run.parsed_output)
                query = query_analysis_from(type("S", (), {"output": out})(), self.graph, domain_id)
            else:
                fallbacks.append("analysis_failed")
        return await self._tutor(student_id, session_id, domain_id, student_message_id, text, query, fallbacks, [])

    # ------------------------------------------------------------------ helpers
    def _history(self, db: Session, session_id, before_seq: int) -> list[DialogueTurn]:
        rows = db.scalars(select(m.Message).where(m.Message.session_id == session_id, m.Message.seq < before_seq)
                          .order_by(m.Message.seq))
        return [DialogueTurn(r.role, r.content) for r in rows]

    def _reason(self, query: QueryAnalysis, snapshot: LearnerSnapshot, fallbacks: list[str]):
        try:
            state = build_relevant_state(query, snapshot, self.graph, self.max_depth)
        except Exception:
            fallbacks.append("graph_unavailable")
            state = build_relevant_state(query, snapshot, _NoPrereqGraph(self.graph), self.max_depth)
        return state

    async def _tutor(self, student_id, session_id, domain_id, msg_id, text, query, fallbacks, evidence_ids) -> TurnOutcome:
        with self.sf() as db:
            snapshot = load_snapshot(db, student_id, domain_id)
        if "analysis_failed" in fallbacks or "state_commit_failed" in fallbacks:
            state = None
            decision = StrategyDecision("GUIDED_PRACTICE", None, (), (), "Fallback: analysis unavailable.", 7)
        else:
            state = self._reason(query, snapshot, fallbacks)
            decision = select_strategy(query, snapshot, state.prereqs)
        composed = compose(text, None, build_live(state, decision, fallbacks), self.cfg, self.prompts)
        used = [self.prompts.common, self.prompts.strategies[decision.strategy]]
        try:
            result = await self.tutor.generate_text(composed.request)
        except ProviderError as exc:
            with self.sf() as db:
                run = record_run(db, purpose="TUTOR", provider=self.cfg.provider, model=self.cfg.model,
                                 composed=composed.record, prompts=used, error=exc, student_id=student_id,
                                 session_id=session_id, message_id=msg_id, fallback_used=bool(fallbacks),
                                 generation_params={"strategy": decision.as_dict(), "fallbacks": fallbacks})
                failed_run_id = run.id
                db.commit()
            return TurnOutcome("TUTOR_FAILED", msg_id, tutor_run_id=failed_run_id, decision=decision,
                               fallbacks=fallbacks + ["tutor_failed"], evidence_ids=evidence_ids)
        with self.sf() as db:
            reply, _ = om.record_message(db, session_id, "assistant", result.text or "")
            run = record_run(db, purpose="TUTOR", provider=self.cfg.provider, model=self.cfg.model,
                             composed=composed.record, prompts=used, result=result, student_id=student_id,
                             session_id=session_id, message_id=reply.id, fallback_used=bool(fallbacks),
                             generation_params={"strategy": decision.as_dict(), "fallbacks": fallbacks,
                                                "student_message_id": str(msg_id)})
            if decision.strategy in TASK_POSING:
                om.open_tutor_task(db, student_id=student_id, domain_id=domain_id, session_id=session_id,
                                   message_id=reply.id, task_text=result.text or "", strategy=decision.strategy)
            db.commit()
            return TurnOutcome("OK", msg_id, result.text, reply.id, run.id, decision, fallbacks, evidence_ids)


class _NoPrereqGraph:
    """Degraded graph view used when prerequisite queries fail: concept lookups only, no prerequisites."""

    def __init__(self, inner: GraphRepository):
        self._inner = inner

    def get_concept(self, cid):
        try:
            return self._inner.get_concept(cid)
        except Exception:
            return None

    def misconceptions_for(self, cid):
        try:
            return self._inner.misconceptions_for(cid)
        except Exception:
            return []

    def prerequisite_paths(self, cid, max_depth):
        return []
