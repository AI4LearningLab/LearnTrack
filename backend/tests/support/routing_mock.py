"""TEST-ONLY provider that answers every LearnTrack call type with schema-valid output.

Outputs are mechanical (not plausible tutoring or labels): they exist to exercise the runner.
`fail` may raise for selected calls; `CrashError` (a BaseException) simulates a killed worker.
"""
from __future__ import annotations

import json

from app.providers.base import RawOutcome
from app.providers.types import FinishReason, TokenUsage

from app.providers.capabilities import CAPABILITIES, Capabilities

from .mock_provider import MockProvider


class CrashError(BaseException):
    pass


def kind_of(request, schema_name) -> str:
    sys = request.system or ""
    if schema_name == "AnalyzerOutput":
        return "analyzer"
    if schema_name == "DirectUpdateOutput":
        return "direct_update"
    if "summarise an earlier tutoring conversation" in sys:
        return "summary"
    return "tutor"


class RoutingMock(MockProvider):
    def __init__(self, name="mock", fail=None, usage=(100, 50), **kw):
        super().__init__(**kw)
        self.name = name
        CAPABILITIES.setdefault(name, Capabilities(temperature="supported"))
        self.fail = fail
        self.usage = usage
        self.kinds: list[str] = []

    async def _call(self, request, json_schema, schema_name) -> RawOutcome:
        kind = kind_of(request, schema_name)
        self.kinds.append(kind)
        self.calls.append((request, json_schema))
        if self.fail is not None:
            self.fail(kind, len(self.kinds), request)
        u = TokenUsage(input_tokens=self.usage[0], output_tokens=self.usage[1])
        if kind == "analyzer":
            data = json.loads(request.messages[0].content.split("\n", 1)[1])
            msg = data["current_student_message"]
            out = {"intent": "DEBUGGING", "target_concept_ids": ["D10"], "starts_new_task": False,
                   "observations": [{"concept_id": "D10", "correctness": "INCORRECT", "evidence_type": "N",
                                     "assistance": "NONE_OBSERVED", "task_difficulty": "BASIC",
                                     "attribution": "STUDENT_OWN", "source_quote": msg, "reason": "mock",
                                     "misconception_events": [{"misconception_id": "M_D10", "signal": "ENDORSE"}]}],
                   "unclassified_misconceptions": []}
            return RawOutcome(json.dumps(out), FinishReason.STOP, u, actual_model=request.model)
        if kind == "direct_update":
            out = {"concepts": [{"concept_id": "D10", "mastery": "NEEDS_SUPPORT", "evidence_sufficiency": "LIMITED",
                                 "conflict": False}, {"concept_id": "ZZ9", "mastery": "UNKNOWN",
                                                      "evidence_sufficiency": "NONE", "conflict": False}],
                   "misconceptions": [{"misconception_id": "M_D10", "status": "CANDIDATE"}]}
            return RawOutcome(json.dumps(out), FinishReason.STOP, u, actual_model=request.model)
        if kind == "summary":
            return RawOutcome("mock summary of the conversation", FinishReason.STOP, u, actual_model=request.model)
        return RawOutcome(f"mock tutor reply ({len(request.messages[0].content)} chars in)", FinishReason.STOP, u,
                          actual_model=request.model)
