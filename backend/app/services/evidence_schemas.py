"""Shared analyzer output contract (product spec section 10, PDF D04).

The analyzer returns *candidate* observations only. It never supplies evidence, message,
student or opportunity identifiers, and never decides eligibility: `extra="forbid"` makes any
such field a schema violation.
"""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class Intent(str, Enum):
    FACTUAL_LOOKUP = "FACTUAL_LOOKUP"            # definition/syntax/terminology, no reasoning about own work (D-020)
    CONCEPT_EXPLANATION = "CONCEPT_EXPLANATION"
    DEBUGGING = "DEBUGGING"
    PRACTICE_REQUEST = "PRACTICE_REQUEST"
    ANSWERING_TASK = "ANSWERING_TASK"            # student responds to a posed task
    ASSESSMENT_HELP = "ASSESSMENT_HELP"
    META_OR_NONEDUCATIONAL = "META_OR_NONEDUCATIONAL"
    OTHER = "OTHER"


class EvidenceType(str, Enum):
    P = "P"
    N = "N"
    W = "W"
    V = "V"
    Z = "Z"
    U = "U"


class Correctness(str, Enum):
    CORRECT = "CORRECT"
    INCORRECT = "INCORRECT"
    MIXED = "MIXED"
    NOT_ASSESSED = "NOT_ASSESSED"


class Assistance(str, Enum):
    NONE_OBSERVED = "NONE_OBSERVED"
    HINT = "HINT"
    ANSWER_GIVEN = "ANSWER_GIVEN"
    UNKNOWN = "UNKNOWN"


class Difficulty(str, Enum):
    BASIC = "BASIC"
    APPLIED = "APPLIED"
    TRANSFER = "TRANSFER"
    UNKNOWN = "UNKNOWN"


class Attribution(str, Enum):
    STUDENT_OWN = "STUDENT_OWN"            # the student asserts it as their own belief/reasoning
    QUOTING_OTHER = "QUOTING_OTHER"        # reports someone else's belief or repeats supplied text
    UNCLEAR = "UNCLEAR"


class Signal(str, Enum):
    ENDORSE = "ENDORSE"
    CORRECT = "CORRECT"


class MisconceptionEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    misconception_id: str
    signal: Signal


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    concept_id: str = Field(description="Local KC id from the supplied catalogue, e.g. D10")
    correctness: Correctness
    evidence_type: EvidenceType
    assistance: Assistance
    task_difficulty: Difficulty
    attribution: Attribution
    source_quote: str = Field(description="Exact contiguous quotation from the CURRENT student message")
    reason: str
    misconception_events: list[MisconceptionEvent]


class AnalyzerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Intent
    target_concept_ids: list[str]
    starts_new_task: bool = Field(description="True if the student begins a new task rather than continuing the open one")
    observations: list[Observation]
    unclassified_misconceptions: list[str] = Field(
        description="Endorsed incorrect beliefs that match no catalogue misconception, described briefly"
    )
