"""PostgreSQL schema (authoritative store for student-specific and research data).

Enumerations are VARCHAR + CHECK constraints so values stay readable in exports and the
constraint list is visible in migrations. All timestamps are timezone-aware UTC.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


ROLES = ("STUDENT", "RESEARCHER", "REVIEWER", "ADMIN")
EVIDENCE_TYPES = ("P", "N", "W", "V", "Z", "U")
CORRECTNESS = ("CORRECT", "INCORRECT", "MIXED", "NOT_ASSESSED")
ASSISTANCE = ("NONE_OBSERVED", "HINT", "ANSWER_GIVEN", "UNKNOWN")
DIFFICULTY = ("BASIC", "APPLIED", "TRANSFER", "UNKNOWN")
MASTERY = ("UNKNOWN", "NEEDS_SUPPORT", "DEVELOPING", "CONFIDENT")
SUFFICIENCY = ("NONE", "LIMITED", "REPEATED")
MISCONCEPTION_STATUS = ("CANDIDATE", "ACTIVE", "RESOLVED", "RETRACTED", "UNCLASSIFIED_PENDING_REVIEW")
# RETRACTED: every supporting event was superseded/retracted; the row is kept (no deletion) for audit.
OPPORTUNITY_KINDS = ("TUTOR_TASK", "STUDENT_TASK", "FIXTURE_CANDIDATE", "ADJUDICATED", "AMBIGUOUS")
RUN_PURPOSES = ("ANALYZER", "TUTOR", "SUMMARY", "DIRECT_UPDATE", "PILOT_ANNOTATOR")
JOB_STATUS = ("QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "PARTIALLY_COMPLETED")
CONDITIONS = ("A1", "A1b", "A2", "A3", "B1", "B2", "B3", "B4", "B5")
SPLITS = ("development", "evaluation", "challenge", "long_history", "dev_variant")
LABEL_SOURCES = ("HUMAN_INDEPENDENT", "HUMAN_ADJUDICATED", "LLM_ASSISTED_PILOT")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ---------------------------------------------------------------- identity
class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    is_tester: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    pilot_notice_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="role"),)


class Student(Base):
    __tablename__ = "students"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), unique=True)
    pseudonym: Mapped[str] = mapped_column(String(64), unique=True)
    # Experimental identities are isolated from real accounts (product spec section 29).
    is_experimental: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    schema_version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    language_pref: Mapped[str | None] = mapped_column(String(16))
    programming_language_pref: Mapped[str | None] = mapped_column(String(32))
    explanation_depth_pref: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    __table_args__ = (
        CheckConstraint("NOT (is_experimental AND user_id IS NOT NULL)", name="experimental_has_no_user"),
    )


# ---------------------------------------------------------------- domain mirror
class Domain(Base):
    __tablename__ = "domains"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))


class DomainVersion(Base):
    __tablename__ = "domain_versions"
    id: Mapped[uuid.UUID] = _pk()
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    graph_version: Mapped[int] = mapped_column(Integer)
    checksum: Mapped[str] = mapped_column(String(64))
    file_manifest: Mapped[dict] = mapped_column(JSONB)
    imported_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("domain_id", "graph_version", "checksum"),)


class DomainConcept(Base):
    """ID mirror of graph concepts for referential integrity; Neo4j stays authoritative for the graph."""

    __tablename__ = "domain_concepts"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # e.g. DSA:D10
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    local_id: Mapped[str] = mapped_column(String(32))
    graph_version: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("domain_id", "local_id"),)


class DomainMisconception(Base):
    __tablename__ = "domain_misconceptions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # e.g. DSA:M_D10
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    concept_id: Mapped[str] = mapped_column(ForeignKey("domain_concepts.id"))
    local_id: Mapped[str] = mapped_column(String(32))


# ---------------------------------------------------------------- learner profile & dialogue
class StudentDomain(Base):
    __tablename__ = "student_domains"
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"), primary_key=True)
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"), primary_key=True)
    graph_version: Mapped[int] = mapped_column(Integer)
    current_learning_goal: Mapped[str | None] = mapped_column(Text)
    recent_concept_ids: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"), index=True)
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    title: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime] = _created()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = _pk()
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    client_request_id: Mapped[str | None] = mapped_column(String(64))  # duplicate-request protection
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        CheckConstraint(_in("role", ("student", "assistant")), name="role"),
        UniqueConstraint("session_id", "seq"),
        UniqueConstraint("session_id", "client_request_id"),
    )


class LearningOpportunity(Base):
    __tablename__ = "learning_opportunities"
    id: Mapped[uuid.UUID] = _pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"), index=True)
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id"))
    opened_by_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    kind: Mapped[str] = mapped_column(String(24))
    task_text: Mapped[str | None] = mapped_column(Text)
    external_ref: Mapped[str | None] = mapped_column(String(64))  # e.g. fixture candidate id "E01-U1"
    grouping_provenance: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    is_open: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (CheckConstraint(_in("kind", OPPORTUNITY_KINDS), name="kind"),)


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    id: Mapped[uuid.UUID] = _pk()
    prompt_id: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("prompt_id", "version"), UniqueConstraint("prompt_id", "sha256"))


class TutorRun(Base):
    """Every LLM call (analyzer, tutor, summary, direct update, pilot annotator) with full audit data."""

    __tablename__ = "tutor_runs"
    id: Mapped[uuid.UUID] = _pk()
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id"), index=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id"))
    message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    purpose: Mapped[str] = mapped_column(String(24))
    provider: Mapped[str] = mapped_column(String(32))
    requested_model: Mapped[str] = mapped_column(String(100))
    actual_model: Mapped[str | None] = mapped_column(String(100))
    prompt_version_ids: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    composed_messages: Mapped[dict] = mapped_column(JSONB)
    generation_params: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    output_text: Mapped[str | None] = mapped_column(Text)
    parsed_output: Mapped[dict | None] = mapped_column(JSONB)
    finish_reason: Mapped[str | None] = mapped_column(String(24))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[float | None] = mapped_column(Numeric(12, 2))
    request_id: Mapped[str | None] = mapped_column(String(200))
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    estimated_cost_usd: Mapped[float | None] = mapped_column(Numeric(14, 8))
    error: Mapped[str | None] = mapped_column(Text)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    experiment_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("experiment_runs.id"), index=True)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (CheckConstraint(_in("purpose", RUN_PURPOSES), name="purpose"),)


# ---------------------------------------------------------------- evidence & state
class LearningEvidence(Base):
    """Append-only candidate and finalized observations, accepted or rejected."""

    __tablename__ = "learning_evidence"
    id: Mapped[uuid.UUID] = _pk()
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)  # global chronological order
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"))
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    concept_id: Mapped[str | None] = mapped_column(ForeignKey("domain_concepts.id"))  # None: unmapped/out-of-scope
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("learning_opportunities.id"))
    message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    analyzer_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tutor_runs.id"))
    evidence_type: Mapped[str] = mapped_column(String(1))
    correctness: Mapped[str] = mapped_column(String(16))
    assistance: Mapped[str] = mapped_column(String(16))
    task_difficulty: Mapped[str] = mapped_column(String(16))
    source_quote: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    misconception_events: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    eligible: Mapped[bool] = mapped_column(Boolean)
    accepted: Mapped[bool] = mapped_column(Boolean)
    rejection_reasons: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    is_decisive: Mapped[bool] = mapped_column(Boolean)
    finalized: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("learning_evidence.id"))
    supersession_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        CheckConstraint(_in("evidence_type", EVIDENCE_TYPES), name="evidence_type"),
        CheckConstraint(_in("correctness", CORRECTNESS), name="correctness"),
        CheckConstraint(_in("assistance", ASSISTANCE), name="assistance"),
        CheckConstraint(_in("task_difficulty", DIFFICULTY), name="task_difficulty"),
        CheckConstraint(
            "NOT is_decisive OR (evidence_type IN ('P','N') AND eligible AND accepted "
            "AND concept_id IS NOT NULL AND opportunity_id IS NOT NULL)",
            name="decisive_consistency",
        ),
        # One current finalized decisive event per (student, domain, concept, opportunity);
        # superseded rows remain auditable outside the index.
        Index(
            "uq_learning_evidence_current_decisive",
            "student_id", "domain_id", "concept_id", "opportunity_id",
            unique=True,
            postgresql_where=text("is_decisive AND finalized AND superseded_by IS NULL"),
        ),
        Index("ix_learning_evidence_student_concept_seq", "student_id", "domain_id", "concept_id", "seq"),
    )


class LearnerState(Base):
    __tablename__ = "learner_states"
    id: Mapped[uuid.UUID] = _pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"))
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    concept_id: Mapped[str] = mapped_column(ForeignKey("domain_concepts.id"))
    mastery: Mapped[str] = mapped_column(String(16))
    evidence_sufficiency: Mapped[str] = mapped_column(String(16))
    conflict: Mapped[bool] = mapped_column(Boolean)
    recent_decisive: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    exposure_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    last_assessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_interacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state_version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    policy_version: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    __table_args__ = (
        UniqueConstraint("student_id", "domain_id", "concept_id"),
        CheckConstraint(_in("mastery", MASTERY), name="mastery"),
        CheckConstraint(_in("evidence_sufficiency", SUFFICIENCY), name="sufficiency"),
        CheckConstraint("exposure_count >= 0", name="exposure_nonneg"),
    )


class LearnerMisconception(Base):
    __tablename__ = "learner_misconceptions"
    id: Mapped[uuid.UUID] = _pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"))
    domain_id: Mapped[str] = mapped_column(ForeignKey("domains.id"))
    concept_id: Mapped[str | None] = mapped_column(ForeignKey("domain_concepts.id"))
    misconception_id: Mapped[str | None] = mapped_column(ForeignKey("domain_misconceptions.id"))
    unclassified_description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    endorsement_streak: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    correction_streak: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    first_detected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supporting_evidence_ids: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    __table_args__ = (
        CheckConstraint(_in("status", MISCONCEPTION_STATUS), name="status"),
        CheckConstraint(
            "(misconception_id IS NOT NULL) <> (status = 'UNCLASSIFIED_PENDING_REVIEW')",
            name="classified_xor_pending",
        ),
        CheckConstraint("endorsement_streak >= 0 AND correction_streak >= 0", name="streaks_nonneg"),
        CheckConstraint("misconception_id IS NULL OR concept_id IS NOT NULL", name="classified_has_concept"),
        Index(
            "uq_learner_misconceptions_student_misconception",
            "student_id", "domain_id", "misconception_id",
            unique=True,
            postgresql_where=text("misconception_id IS NOT NULL"),
        ),
    )


class LearnerStateHistory(Base):
    __tablename__ = "learner_state_history"
    id: Mapped[uuid.UUID] = _pk()
    learner_state_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learner_states.id"), index=True)
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("learning_evidence.id"))
    cause: Mapped[str] = mapped_column(String(32))  # EVIDENCE | REBUILD | SUPERSESSION
    previous: Mapped[dict | None] = mapped_column(JSONB)
    new: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created()


class MisconceptionHistory(Base):
    __tablename__ = "misconception_history"
    id: Mapped[uuid.UUID] = _pk()
    learner_misconception_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learner_misconceptions.id"), index=True)
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("learning_evidence.id"))
    previous_status: Mapped[str | None] = mapped_column(String(32))
    new_status: Mapped[str] = mapped_column(String(32))
    endorsement_streak: Mapped[int] = mapped_column(Integer)
    correction_streak: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created()


# ---------------------------------------------------------------- research datasets
class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(32))
    checksum: Mapped[str] = mapped_column(String(64))
    file_manifest: Mapped[dict] = mapped_column(JSONB)
    errata_version: Mapped[str | None] = mapped_column(String(32))
    is_synthetic: Mapped[bool] = mapped_column(Boolean)
    imported_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("name", "version", "checksum"),)


class Scenario(Base):
    """Runtime-visible dialogue only. Design metadata lives in scenario_metadata."""

    __tablename__ = "scenarios"
    id: Mapped[uuid.UUID] = _pk()
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset_versions.id"))
    scenario_id: Mapped[str] = mapped_column(String(32))
    split: Mapped[str] = mapped_column(String(24))
    assessment_mode: Mapped[str] = mapped_column(String(32))
    history: Mapped[list] = mapped_column(JSONB)
    final: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("dataset_version_id", "scenario_id"),
        CheckConstraint(_in("split", SPLITS), name="split"),
    )


class ScenarioMetadata(Base):
    """Hidden design metadata; must never be read by prompt-building code."""

    __tablename__ = "scenario_metadata"
    scenario_pk: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id"), primary_key=True)
    category: Mapped[str] = mapped_column(String(64))
    target_concept: Mapped[str] = mapped_column(String(64))
    provenance: Mapped[str] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(32))


class ExperimentRun(Base):
    __tablename__ = "experiment_runs"
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", server_default=text("'QUEUED'"))
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset_versions.id"))
    frozen_config: Mapped[dict] = mapped_column(JSONB)
    config_sha256: Mapped[str] = mapped_column(String(64))
    git_commit: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Stage 4 (migration 0003): cost gate and stop reason.
    cost_estimate: Mapped[dict | None] = mapped_column(JSONB)
    cost_estimate_sha256: Mapped[str | None] = mapped_column(String(64))
    budget_usd: Mapped[float | None] = mapped_column(Numeric(14, 6))
    confirmed_estimate_sha256: Mapped[str | None] = mapped_column(String(64))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmation_note: Mapped[str | None] = mapped_column(Text)
    stop_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (CheckConstraint(_in("status", JOB_STATUS), name="status"),)


class ExperimentResponse(Base):
    __tablename__ = "experiment_responses"
    id: Mapped[uuid.UUID] = _pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("experiment_runs.id"))
    scenario_pk: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id"))
    condition: Mapped[str] = mapped_column(String(8))
    repetition: Mapped[int] = mapped_column(Integer)
    tutor_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tutor_runs.id"))
    status: Mapped[str] = mapped_column(String(24))
    output: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("run_id", "scenario_pk", "condition", "repetition"),
        CheckConstraint(_in("condition", CONDITIONS), name="condition"),
        CheckConstraint(_in("status", JOB_STATUS), name="status"),
        CheckConstraint("repetition >= 1", name="repetition_positive"),
    )


class ExperimentReplay(Base):
    """Shared history replay for one (run, scenario, repetition): feeds A2, B3 and B5 (DECISION_LOG D-051)."""

    __tablename__ = "experiment_replays"
    id: Mapped[uuid.UUID] = _pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("experiment_runs.id"))
    scenario_pk: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id"))
    repetition: Mapped[int] = mapped_column(Integer)
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id"))
    status: Mapped[str] = mapped_column(String(24))
    trace: Mapped[dict | None] = mapped_column(JSONB)
    final_query: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("run_id", "scenario_pk", "repetition"),
        CheckConstraint(_in("status", JOB_STATUS), name="status"),
    )


class HumanAnnotation(Base):
    """Turn/state labels. `label_source` keeps LLM-assisted pilot labels distinguishable (hard rule 3)."""

    __tablename__ = "human_annotations"
    id: Mapped[uuid.UUID] = _pk()
    scenario_pk: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id"))
    message_ref: Mapped[str] = mapped_column(String(64))
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    label_source: Mapped[str] = mapped_column(String(24))
    labeller_model: Mapped[str | None] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        CheckConstraint(_in("label_source", LABEL_SOURCES), name="label_source"),
        CheckConstraint(_in("status", ("DRAFT", "SUBMITTED")), name="status"),
        CheckConstraint(
            "(label_source = 'LLM_ASSISTED_PILOT') = (labeller_model IS NOT NULL AND reviewer_id IS NULL)",
            name="pilot_labels_are_model_labels",
        ),
    )


class ResponseRating(Base):
    __tablename__ = "response_ratings"
    id: Mapped[uuid.UUID] = _pk()
    experiment_response_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("experiment_responses.id"))
    rater_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    rater_kind: Mapped[str] = mapped_column(String(16))
    rater_model: Mapped[str | None] = mapped_column(String(100))
    blind_response_id: Mapped[str] = mapped_column(String(32))
    correctness: Mapped[int] = mapped_column(Integer)
    relevance: Mapped[int] = mapped_column(Integer)
    pedagogical_fit: Mapped[int] = mapped_column(Integer)
    personalization: Mapped[int] = mapped_column(Integer)
    continuity: Mapped[int] = mapped_column(Integer)
    flags: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    condition_guess: Mapped[str | None] = mapped_column(String(8))  # blinding check
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("experiment_response_id", "rater_id"),
        CheckConstraint(_in("rater_kind", ("HUMAN", "LLM_PILOT")), name="rater_kind"),
        CheckConstraint(
            " AND ".join(f"{c} BETWEEN 1 AND 5" for c in ("correctness", "relevance", "pedagogical_fit", "personalization", "continuity")),
            name="scores_1_5",
        ),
    )


class ProductTurnTrace(Base):
    """Live product diagnostic journal; separate from experimental results and learner evidence."""
    __tablename__ = "product_turn_traces"
    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    events: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

# Deployment-only account access controls. Never used by the research runner.
class PilotInvite(Base):
    __tablename__ = "pilot_invites"
    id: Mapped[uuid.UUID] = _pk()
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    claimed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), unique=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class PilotRequest(Base):
    __tablename__ = "pilot_requests"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    request_id: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    retries: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("session_id", "request_id"),)


class PilotUsageEvent(Base):
    __tablename__ = "pilot_usage_events"
    id: Mapped[uuid.UUID] = _pk()
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pilot_requests.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
