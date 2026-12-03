"""Persist every LLM call (success or failure) as a tutor_runs row with the exact composed messages."""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app import models as m
from app.providers.exceptions import ProviderError
from app.providers.types import LLMResult

from .prompt_registry import PromptTemplate, persist_prompt


def record_run(db: Session, *, purpose: str, provider: str, model: str, composed: dict,
               prompts: list[PromptTemplate], result: LLMResult | None = None, error: ProviderError | None = None,
               student_id: uuid.UUID | None = None, session_id: uuid.UUID | None = None,
               message_id: uuid.UUID | None = None, generation_params: dict | None = None,
               parsed: dict | None = None, fallback_used: bool = False,
               experiment_run_id: uuid.UUID | None = None) -> m.TutorRun:
    ids = [str(persist_prompt(db, p).id) for p in prompts]
    run = m.TutorRun(student_id=student_id, session_id=session_id, message_id=message_id, purpose=purpose,
                     provider=provider, requested_model=model, prompt_version_ids=ids, composed_messages=composed,
                     generation_params=generation_params or {}, fallback_used=fallback_used,
                     experiment_run_id=experiment_run_id)
    if result is not None:
        u = result.usage
        run.actual_model, run.output_text, run.finish_reason = result.actual_model, result.text, result.finish_reason.value
        run.parsed_output = parsed
        run.input_tokens, run.output_tokens = u.input_tokens, u.output_tokens
        run.reasoning_tokens, run.cached_input_tokens = u.reasoning_tokens, u.cached_input_tokens
        run.duration_ms, run.request_id = result.duration_ms, result.request_id
        run.retry_count, run.estimated_cost_usd = result.retry_count, result.estimated_cost_usd
        if result.dropped_params or result.warnings:
            run.generation_params = {**run.generation_params, "dropped_params": result.dropped_params,
                                     "warnings": result.warnings}
    if error is not None:
        run.error = f"{type(error).__name__}: {error}"
    db.add(run)
    db.flush()
    return run
