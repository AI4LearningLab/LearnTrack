"""Durable experiment runner (spec section 29; DECISION_LOG D-050..D-055).

Lifecycle:  plan (freeze + estimate + enqueue)  ->  confirm (paid runs only)  ->  execute / resume.
- Every (scenario, condition, repetition) is one experiment_responses row, created QUEUED at plan
  time. Execution is idempotent: COMPLETED items are never redone; RUNNING items left by a crash
  are reset to QUEUED on resume; FAILED items are retried on resume up to MAX_ATTEMPTS.
- A2, B3 and B5 share one history replay per (scenario, repetition), stored in
  experiment_replays, so the three see the same pre-query state (D-051).
- Each replay / A3 run uses a fresh experimental learner: runs never touch real accounts and
  repetitions never share state.
- Paid gate: if any component uses a paid provider, execution refuses unless the run was
  confirmed with the SHA-256 of its stored cost estimate and the estimate is complete. A spend
  cap (upper-bound estimate x budget_margin) stops the run with stop_reason if reached.
- Drift gate: execution refuses if any frozen prompt file changed.
Single worker per run, enforced with a PostgreSQL advisory lock (a second worker is refused).
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app import models as m
from app.providers.exceptions import is_transport_error
from app.graph.repository import GraphRepository
from app.providers.base import LLMProvider
from app.services import opportunity_manager as om
from app.services.direct_update import DirectStateUpdater
from app.services.evidence_analyzer import EvidenceAnalyzer
from app.services.evidence_schemas import Observation
from app.services.evidence_validator import GateDecision
from app.services.history_summarizer import HistorySummarizer
from app.services.learner_snapshot import load_snapshot, state_record
from app.services.learner_state_manager import LearnerStateService
from app.services.replay import HistoryTurn, analyze_final_query, new_experimental_learner, replay_history
from app.services.run_recorder import record_run
from app.services.strategy_selector import QueryAnalysis, select_strategy
from app.services.tutor_context import (PromptSet, TranscriptTurn, TutorConfig, build_b1, build_b2, build_b3, build_b4,
                                        build_b5, build_relevant_state, compose)

from .config import ExperimentConfig, check_prompt_drift, freeze, HELDOUT_SPLITS
from app.services.evidence_context import enrich_from_db
from app.services.prompt_registry import load_prompt
from .cost import estimate, is_paid

MAX_ATTEMPTS = 3
DOMAIN = "DSA"


class GateRefused(PermissionError):
    pass


class BudgetExhausted(RuntimeError):
    pass


ProviderBuilder = Callable[[str], LLMProvider]


def _now():
    return datetime.now(UTC)


class ExperimentService:
    def __init__(self, session_factory: sessionmaker, graph: GraphRepository, provider_builder: ProviderBuilder):
        self.sf, self.graph, self.build = session_factory, graph, provider_builder
        self._providers: dict[str, LLMProvider] = {}

    def _provider(self, name: str) -> LLMProvider:
        if name not in self._providers:
            self._providers[name] = self.build(name)
        return self._providers[name]

    # ------------------------------------------------------------------ plan / confirm
    def plan(self, cfg: ExperimentConfig) -> uuid.UUID:
        with self.sf() as db:
            frozen, cfg_sha, ds_id = freeze(db, cfg)
            if "A3" in cfg.conditions:
                missing = [s["scenario_id"] for s in frozen["scenarios"] if not self._adjudicated(db, s["scenario_pk"])]
                if missing:
                    raise ValueError(f"A3 needs adjudicated human evidence; none for {', '.join(missing)} (not executed)")
            rows = {str(r.id): r for r in db.scalars(select(m.Scenario).where(
                m.Scenario.id.in_([uuid.UUID(s["scenario_pk"]) for s in frozen["scenarios"]])))}
            scen = [{"scenario_id": rows[s["scenario_pk"]].scenario_id, "history": rows[s["scenario_pk"]].history,
                     "final": rows[s["scenario_pk"]].final, "assessment_mode": rows[s["scenario_pk"]].assessment_mode}
                    for s in frozen["scenarios"]]
            est, est_sha = estimate(cfg, frozen, scen, self.graph, DOMAIN)
            budget = round(est["total_upper_usd"] * cfg.budget_margin, 6) if est["paid"] and est["complete"] else None
            run = m.ExperimentRun(name=cfg.name, status="QUEUED", dataset_version_id=ds_id, frozen_config=frozen,
                                  config_sha256=cfg_sha, git_commit=frozen["git_commit"], cost_estimate=est,
                                  cost_estimate_sha256=est_sha, budget_usd=budget)
            db.add(run)
            db.flush()
            for s in frozen["scenarios"]:
                for c in cfg.conditions:
                    for r in range(1, cfg.repetitions + 1):
                        db.add(m.ExperimentResponse(run_id=run.id, scenario_pk=uuid.UUID(s["scenario_pk"]), condition=c,
                                                    repetition=r, status="QUEUED"))
            db.commit()
            return run.id

    def confirm(self, run_id: uuid.UUID, estimate_sha256: str, note: str) -> None:
        """Record the researcher's explicit confirmation of THIS estimate (hash must match)."""
        with self.sf() as db:
            run = db.get(m.ExperimentRun, run_id)
            if run.cost_estimate_sha256 != estimate_sha256:
                raise GateRefused("estimate hash does not match the stored estimate")
            if not run.cost_estimate["complete"]:
                raise GateRefused("estimate is incomplete (unpriced model); a paid run cannot be confirmed")
            run.confirmed_estimate_sha256, run.confirmed_at, run.confirmation_note = estimate_sha256, _now(), note
            db.commit()

    # ------------------------------------------------------------------ execute
    async def execute(self, run_id: uuid.UUID, *, max_items: int | None = None) -> dict:
        """Single worker per run, enforced by a PostgreSQL advisory lock held for the whole execution."""
        key = int.from_bytes(run_id.bytes[:8], "big", signed=True)
        conn = self.sf.kw["bind"].connect()
        try:
            if not conn.execute(select(func.pg_try_advisory_lock(key))).scalar():
                raise GateRefused("another worker is executing this run")
            try:
                return await self._execute(run_id, max_items)
            finally:
                conn.execute(select(func.pg_advisory_unlock(key)))
        finally:
            conn.close()

    async def _execute(self, run_id: uuid.UUID, max_items: int | None) -> dict:
        with self.sf() as db:
            run = db.get(m.ExperimentRun, run_id)
            cfg = ExperimentConfig.model_validate(run.frozen_config["config"])
            if run.status in ("COMPLETED", "CANCELLED"):
                return self.status(run_id)
            if cfg.split in HELDOUT_SPLITS and run.cost_estimate["paid"]:
                raise GateRefused("RC2 development build: execute paid held-out runs in their original verified checkout, or approve a new research freeze")
            if run.cost_estimate["paid"] and run.frozen_config.get("versions", {}).get("pipeline_revision") != "rc2":
                raise GateRefused("Older incomplete run: use its original checkout or plan a new development run")
            drift = check_prompt_drift(run.frozen_config)
            if drift:
                raise GateRefused(f"prompt files changed since freezing: {', '.join(drift)}; plan a new run")
            if run.cost_estimate["paid"]:
                if run.confirmed_estimate_sha256 != run.cost_estimate_sha256:
                    raise GateRefused("paid run not confirmed: show the estimate and confirm its hash first")
            if run.status in ("COMPLETED", "CANCELLED"):
                return self.status(run_id)
            db.execute(update(m.ExperimentResponse).where(m.ExperimentResponse.run_id == run_id,
                                                          m.ExperimentResponse.status == "RUNNING").values(status="QUEUED"))
            db.execute(update(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id,
                                                        m.ExperimentReplay.status == "RUNNING").values(status="QUEUED"))
            run.status, run.started_at, run.stop_reason = "RUNNING", run.started_at or _now(), None
            db.commit()
            frozen = run.frozen_config
            budget = float(run.budget_usd) if run.budget_usd is not None else None

        done = 0
        try:
            for s in frozen["scenarios"]:
                spk = uuid.UUID(s["scenario_pk"])
                for rep in range(1, cfg.repetitions + 1):
                    for cond in cfg.conditions:
                        if max_items is not None and done >= max_items:
                            return self._finish(run_id, partial_ok=True)
                        with self.sf() as db:
                            item = db.scalar(select(m.ExperimentResponse).where(
                                m.ExperimentResponse.run_id == run_id, m.ExperimentResponse.scenario_pk == spk,
                                m.ExperimentResponse.condition == cond, m.ExperimentResponse.repetition == rep))
                            if item.status == "COMPLETED" or (item.status == "FAILED" and item.attempts >= MAX_ATTEMPTS):
                                continue
                            self._check_budget(db, run_id, budget)
                            item.status, item.attempts = "RUNNING", item.attempts + 1
                            db.commit()
                            item_id = item.id
                        try:
                            output, tutor_run_id = await self._run_item(run_id, cfg, spk, rep, cond)
                            status, error = "COMPLETED", None
                        except BudgetExhausted:
                            raise
                        except Exception as exc:   # recorded, never hidden
                            output, tutor_run_id, status, error = None, None, "FAILED", f"{type(exc).__name__}: {exc}"
                        with self.sf() as db:
                            item = db.get(m.ExperimentResponse, item_id)
                            item.status, item.output, item.error = status, output, error
                            item.tutor_run_id, item.finished_at = tutor_run_id, _now()
                            db.commit()
                        done += 1
        except BudgetExhausted as exc:
            with self.sf() as db:
                run = db.get(m.ExperimentRun, run_id)
                run.stop_reason = str(exc)
                db.commit()
            return self._finish(run_id, partial_ok=False)
        return self._finish(run_id, partial_ok=False)

    def _check_budget(self, db: Session, run_id, budget: float | None) -> None:
        if budget is None:
            return
        spent = float(db.scalar(select(func.coalesce(func.sum(m.TutorRun.estimated_cost_usd), 0))
                                .where(m.TutorRun.experiment_run_id == run_id)))
        if spent >= budget:
            raise BudgetExhausted(f"spend cap reached: ${spent:.4f} >= ${budget:.4f}")

    def _finish(self, run_id, partial_ok: bool = False) -> dict:
        """COMPLETED only when every item completed; otherwise PARTIALLY_COMPLETED (resumable)."""
        with self.sf() as db:
            run = db.get(m.ExperimentRun, run_id)
            counts = dict(db.execute(select(m.ExperimentResponse.status, func.count()).where(
                m.ExperimentResponse.run_id == run_id).group_by(m.ExperimentResponse.status)).all())
            if counts.get("COMPLETED", 0) == sum(counts.values()):
                run.status, run.finished_at = "COMPLETED", _now()
            else:
                run.status = "PARTIALLY_COMPLETED"
            db.commit()
        return self.status(run_id)

    def status(self, run_id: uuid.UUID) -> dict:
        with self.sf() as db:
            run = db.get(m.ExperimentRun, run_id)
            counts = dict(db.execute(select(m.ExperimentResponse.status, func.count()).where(
                m.ExperimentResponse.run_id == run_id).group_by(m.ExperimentResponse.status)).all())
            spent = db.scalar(select(func.sum(m.TutorRun.estimated_cost_usd)).where(m.TutorRun.experiment_run_id == run_id))
            unpriced = db.scalar(select(func.count()).select_from(m.TutorRun).where(
                m.TutorRun.experiment_run_id == run_id, m.TutorRun.estimated_cost_usd.is_(None)))
            return {"run_id": str(run_id), "status": run.status, "items": counts, "stop_reason": run.stop_reason,
                    "spent_usd": float(spent) if spent is not None else 0.0, "calls_without_cost": unpriced,
                    "llm_calls": db.scalar(select(func.count()).select_from(m.TutorRun).where(
                        m.TutorRun.experiment_run_id == run_id)),
                    "estimate_sha256": run.cost_estimate_sha256, "config_sha256": run.config_sha256}

    # ------------------------------------------------------------------ items
    def _scenario(self, spk) -> tuple[list[HistoryTurn], str, str | None, str]:
        """Dialogue only. ScenarioMetadata (category, target, provenance) is never read here."""
        with self.sf() as db:
            row = db.get(m.Scenario, spk)
            hist = [HistoryTurn(t["id"], t["session"], t["role"], t["content"], t.get("opportunity_id")) for t in row.history]
            return hist, row.final["content"], row.assessment_mode, row.scenario_id

    async def _run_item(self, run_id, cfg: ExperimentConfig, spk, rep: int, cond: str) -> tuple[dict, uuid.UUID | None]:
        hist, final, mode, ref = self._scenario(spk)
        if cond in ("A2", "B3", "B5"):
            replay = await self._ensure_replay(run_id, cfg, spk, rep, hist, final, ref, need_final=cond != "A2")
            if cond == "A2":
                return {"turn_states": replay["trace"]["turn_states"], "failed_turns": replay["trace"]["failed_turns"],
                        "replay_id": replay["id"]}, None
            return await self._tutor_item(run_id, cfg, cond, final, mode, replay=replay)
        if cond in ("B1", "B2", "B4"):
            return await self._tutor_item(run_id, cfg, cond, final, mode, hist=hist)
        if cond in ("A1", "A1b"):
            return await self._direct_item(run_id, cfg, cond, hist), None
        if cond == "A3":
            return await self._a3_item(run_id, cfg, spk, hist, ref), None
        raise ValueError(cond)

    async def _ensure_replay(self, run_id, cfg, spk, rep, hist, final, ref, need_final: bool) -> dict:
        with self.sf() as db:
            row = db.scalar(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id,
                                                             m.ExperimentReplay.scenario_pk == spk,
                                                             m.ExperimentReplay.repetition == rep))
            if row is not None and row.status == "COMPLETED" and (row.final_query is not None or not need_final):
                return {"id": str(row.id), "student_id": row.student_id, "trace": row.trace, "final_query": row.final_query}
        analyzer = EvidenceAnalyzer(self._provider(cfg.analyzer.provider), cfg.analyzer.model, self.graph,
                                    max_tokens=cfg.analyzer.max_output_tokens, temperature=cfg.analyzer.temperature)
        with self.sf() as db:
            row = db.scalar(select(m.ExperimentReplay).where(m.ExperimentReplay.run_id == run_id,
                                                             m.ExperimentReplay.scenario_pk == spk,
                                                             m.ExperimentReplay.repetition == rep))
            if row is None or row.status != "COMPLETED":
                if row is None:
                    row = m.ExperimentReplay(run_id=run_id, scenario_pk=spk, repetition=rep, status="RUNNING")
                    db.add(row)
                # a fresh learner per attempt: a crashed attempt's partial learner is abandoned, never reused
                st = new_experimental_learner(db, DOMAIN, f"{ref}-r{rep}")
                row.student_id, row.status = st.id, "RUNNING"
                db.commit()
                trace = await replay_history(db, self.graph, analyzer, student_id=st.id, domain_id=DOMAIN, history=hist,
                                             scenario_ref=ref, policy_version=cfg.policy_version,
                                             experiment_run_id=run_id)
                row = db.merge(row)
                tr = trace.as_dict()
                n_student = sum(1 for t in hist if t.role != "assistant")
                if tr.get("transport_failed_turns"):
                    # D-070: quota/timeout/5xx is not model behaviour; retry the whole replay on resume
                    bad = tr["transport_failed_turns"]
                    row.trace, row.status, row.error = tr, "FAILED", f"transport errors on turns {bad}"
                    db.commit()
                    raise RuntimeError(f"replay failed: transport errors on turns {bad}")
                if n_student and len(tr.get("failed_turns", [])) >= n_student:
                    # D-069: a replay whose every turn failed is not a result; never reuse it for A2/B3/B5
                    row.trace, row.status, row.error = tr, "FAILED", f"all {n_student} student turns failed"
                    db.commit()
                    raise RuntimeError(f"replay failed: all {n_student} student turns failed")
                if cfg.context_version and tr.get("failed_turns"):
                    row.trace, row.status, row.error = tr, "FAILED", f"incomplete evidence replay: {tr['failed_turns']}"
                    db.commit()
                    raise RuntimeError(row.error)
                row.trace, row.status, row.error = tr, "COMPLETED", None
                db.commit()
            if need_final and row.final_query is None:
                fq = await analyze_final_query(db, self.graph, analyzer, student_id=row.student_id, domain_id=DOMAIN,
                                               history=hist, final_text=final, experiment_run_id=run_id)
                if is_transport_error(fq.error) or (cfg.context_version and fq.error is not None):
                    raise RuntimeError(f"final-query analysis failed: {type(fq.error).__name__}: {fq.error}")
                row = db.merge(row)
                row.final_query = {"intent": fq.query.intent, "targets": list(fq.query.target_concept_ids),
                                   "source": fq.query.source, "observations": fq.observations,
                                   "analyzer_run_id": str(fq.run_id)}
                db.commit()
            return {"id": str(row.id), "student_id": row.student_id, "trace": row.trace, "final_query": row.final_query}

    async def _tutor_item(self, run_id, cfg, cond, final, mode, hist=None, replay=None):
        tcfg = TutorConfig(cfg.tutor.provider, cfg.tutor.model, cfg.tutor.max_output_tokens, cfg.tutor.temperature)
        prompts = PromptSet.load()
        if cfg.context_version:
            prompts = PromptSet(load_prompt("common_tutor_v2"), prompts.strategies)
        extra: dict = {}
        if cond == "B1":
            ctx = build_b1()
        elif cond == "B2":
            ctx = build_b2([TranscriptTurn(t.role, t.content, t.session) for t in hist])
        elif cond == "B4":
            summ = HistorySummarizer(self._provider(cfg.summary.provider), cfg.summary.model,
                                     max_tokens=cfg.summary.max_output_tokens, temperature=cfg.summary.temperature)
            out = await summ.summarize([TranscriptTurn(t.role, t.content, t.session) for t in hist])
            with self.sf() as db:
                srun = record_run(db, purpose="SUMMARY", provider=cfg.summary.provider, model=cfg.summary.model,
                                  composed=out.composed, prompts=[out.prompt], result=out.result, error=out.error,
                                  experiment_run_id=run_id)
                db.commit()
                srun_id = srun.id
            if out.summary is None:
                raise RuntimeError(f"B4 summary failed: {out.error}")
            ctx = build_b4(out.summary)
            extra = {"summary": out.summary, "summary_run_id": str(srun_id)}
        else:
            fq = replay["final_query"]
            query = QueryAnalysis(fq["intent"], tuple(fq["targets"]), fq["source"])
            with self.sf() as db:
                snap = load_snapshot(db, replay["student_id"], DOMAIN)
            rs = build_relevant_state(query, snap, self.graph, cfg.prerequisite_max_depth)
            if cfg.context_version:
                with self.sf() as db:
                    rs = enrich_from_db(db, replay["student_id"], snap, rs)
            if cond == "B3":
                ctx = build_b3(rs)
            else:
                decision = select_strategy(query, snap, rs.prereqs)
                ctx = build_b5(rs, decision)
                extra = {"strategy": decision.as_dict()}
            extra["replay_id"] = replay["id"]
        composed = compose(final, mode, ctx, tcfg, prompts)
        if cfg.context_version:
            composed.record["composer_version"] = cfg.context_version
        used = [prompts.common] + ([prompts.strategies[ctx.strategy.strategy]] if ctx.strategy else [])
        provider = self._provider(cfg.tutor.provider)
        try:
            result = await provider.generate_text(composed.request)
            error = None
        except Exception as exc:
            result, error = None, exc
        with self.sf() as db:
            trun = record_run(db, purpose="TUTOR", provider=cfg.tutor.provider, model=cfg.tutor.model,
                              composed=composed.record, prompts=used, result=result,
                              error=error if error is not None and hasattr(error, "provider") else None,
                              experiment_run_id=run_id, generation_params={"condition": cond})
            if error is not None and trun.error is None:
                trun.error = f"{type(error).__name__}: {error}"
            db.commit()
            trun_id = trun.id
        if error is not None:
            raise RuntimeError(f"tutor call failed: {type(error).__name__}: {error}")
        return {"text": result.text, "condition": cond, **extra}, trun_id

    async def _direct_item(self, run_id, cfg, cond, hist) -> dict:
        upd = DirectStateUpdater(self._provider(cfg.direct_update.provider), cfg.direct_update.model, self.graph, cond,
                                 max_tokens=cfg.direct_update.max_output_tokens,
                                 temperature=cfg.direct_update.temperature)
        prior: dict = {"concepts": {}, "misconceptions": {}}
        states, failed, problems = [], [], {}
        last_tutor = None
        for t in hist:
            if t.role == "assistant":
                last_tutor = t.content
                continue
            step = await upd.step(DOMAIN, t.ref, prior, last_tutor, t.content)
            with self.sf() as db:
                record_run(db, purpose="DIRECT_UPDATE", provider=cfg.direct_update.provider, model=cfg.direct_update.model,
                           composed=step.composed, prompts=[upd.prompt], result=step.result, error=step.error,
                           parsed=step.state if step.ok else None, experiment_run_id=run_id,
                           fallback_used=not step.ok)
                db.commit()
            if not step.ok:
                if is_transport_error(step.error):
                    # D-070: retry the item on resume instead of storing a quota error as a model failure
                    raise RuntimeError(f"{cond} transport error on {t.ref}: {type(step.error).__name__}: {step.error}")
                failed.append(t.ref)
            if step.problems:
                problems[t.ref] = step.problems
            prior = step.state
            states.append({"turn": t.ref, "state": prior})
        if states and len(failed) == len(states):
            # D-069: every direct-update call failed, so the item is FAILED (retried on resume), not COMPLETED
            raise RuntimeError(f"{cond} direct update failed on all {len(states)} student turns")
        return {"turn_states": states, "failed_turns": failed, "id_problems": problems}

    # ------------------------------------------------------------------ A3
    @staticmethod
    def _adjudicated(db: Session, scenario_pk: str) -> list[m.HumanAnnotation]:
        return list(db.scalars(select(m.HumanAnnotation).where(
            m.HumanAnnotation.scenario_pk == uuid.UUID(str(scenario_pk)),
            m.HumanAnnotation.label_source == "HUMAN_ADJUDICATED", m.HumanAnnotation.status == "SUBMITTED")))

    async def _a3_item(self, run_id, cfg, spk, hist, ref) -> dict:
        """Adjudicated human evidence through the SAME policy (no analyzer, no validator)."""
        with self.sf() as db:
            labels = {a.message_ref: a.payload for a in self._adjudicated(db, str(spk))}
            if not labels:
                raise RuntimeError("no adjudicated human evidence (not executed)")
            st = new_experimental_learner(db, DOMAIN, f"{ref}-A3")
            sess = m.Session(student_id=st.id, domain_id=DOMAIN, title="A3")
            db.add(sess)
            db.commit()
            states = []
            for t in hist:
                if t.role != "student":
                    continue
                payload = labels.get(t.ref)
                if payload:
                    opp = om.fixture_opportunity(db, student_id=st.id, domain_id=DOMAIN, session_id=sess.id,
                                                 candidate_ref=payload.get("adjudicated_opportunity_id") or t.opportunity_ref or t.ref,
                                                 scenario_id=ref)
                    decisions = []
                    for o in payload.get("observations", []):
                        obs = Observation.model_validate({k: o[k] for k in Observation.model_fields})
                        decisions.append(GateDecision(obs, True, bool(o.get("eligible")), ["human_adjudicated"]))
                    LearnerStateService(db, cfg.policy_version).commit_turn(
                        student_id=st.id, domain_id=DOMAIN, message_id=None, opportunity_id=opp.id, decisions=decisions)
                states.append({"turn": t.ref, "state": state_record(load_snapshot(db, st.id, DOMAIN))})
            return {"turn_states": states, "student_id": str(st.id)}
