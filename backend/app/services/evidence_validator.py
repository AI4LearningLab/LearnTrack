"""Evidence Validation Gate (product spec section 11, PDF D04, AUDIT weakness h).

Independent backend component: decides `accepted` (structurally valid, stored as evidence) and
`eligible` (may change mastery: P/N only). Every candidate is returned with explicit
rejection/ineligibility reasons, accepted or not.

What this gate CAN verify: identifiers, catalogue membership, quote provenance in the current
student message, type/correctness/signal consistency, assistance and attribution fields,
opportunity presence, duplicates and same-opportunity conflicts.
What it CANNOT verify: whether the analyzer's interpretation is educationally correct. A matching
quote establishes provenance only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .evidence_schemas import Observation

TYPE_CORRECTNESS = {"P": {"CORRECT"}, "W": {"CORRECT"}, "N": {"INCORRECT"}, "V": {"INCORRECT"}}
EXPECTED_SIGNAL = {"P": "CORRECT", "N": "ENDORSE"}
MIN_QUOTE_TOKENS = 3


def normalise(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip().lower()


@dataclass(frozen=True)
class GateContext:
    domain_id: str
    student_message: str
    preceding_tutor_message: str | None
    concept_ids: frozenset[str]                      # local ids in the catalogue
    misconception_concepts: dict[str, str]           # local misconception id -> local concept id
    opportunity_ref: str | None                      # server-managed opportunity (None -> no decisive evidence)
    finalized_decisive: dict[str, str] = field(default_factory=dict)  # concept -> existing current type in this opportunity


@dataclass
class GateDecision:
    observation: Observation
    accepted: bool
    eligible: bool
    reasons: list[str]
    collapsed_to_u: bool = False
    conflicts_with_existing: bool = False   # different decisive type already finalized in this opportunity
    duplicate_of_existing: bool = False

    @property
    def is_decisive(self) -> bool:
        return self.accepted and self.eligible and self.observation.evidence_type.value in ("P", "N")


def _quote_ok(quote: str, message: str) -> tuple[bool, str | None]:
    q, msg = normalise(quote), normalise(message)
    if not q:
        return False, "empty_quote"
    if q not in msg:
        return False, "quote_not_in_student_message"
    if len(q.split()) < MIN_QUOTE_TOKENS and q != msg:
        return False, "quote_too_short"
    return True, None


def validate_observations(observations: list[Observation], ctx: GateContext) -> list[GateDecision]:
    decisions = [_validate_one(o, ctx) for o in observations]

    # Same concept, same opportunity, within one batch: conflicting decisive evidence -> U (PDF D04);
    # repeated same-type decisive evidence -> keep the first, mark the rest duplicates.
    by_concept: dict[str, list[GateDecision]] = {}
    for d in decisions:
        if d.is_decisive:
            by_concept.setdefault(d.observation.concept_id, []).append(d)
    for group in by_concept.values():
        types = {d.observation.evidence_type.value for d in group}
        if len(types) > 1:
            for d in group:
                d.eligible = False
                d.collapsed_to_u = True
                d.reasons.append("conflicting_decisive_evidence_in_opportunity")
        else:
            for d in group[1:]:
                d.eligible = False
                d.reasons.append("duplicate_in_opportunity")

    check_against_finalized(decisions, ctx.finalized_decisive)
    return decisions


def check_against_finalized(decisions: list[GateDecision], finalized_decisive: dict[str, str]) -> None:
    """Compare still-decisive candidates with evidence already finalized for this opportunity.

    Called by the validator and again by the learner-state service under the per-learner lock,
    so a concurrent commit cannot slip a second decisive event into the same opportunity.
    """
    for d in decisions:
        if d.collapsed_to_u and d.accepted and d.observation.concept_id in finalized_decisive:
            d.conflicts_with_existing = True
            if "conflicts_with_finalized_evidence_in_opportunity" not in d.reasons:
                d.reasons.append("conflicts_with_finalized_evidence_in_opportunity")
            continue
        if not d.is_decisive:
            continue
        existing = finalized_decisive.get(d.observation.concept_id)
        if existing is None:
            continue
        if existing == d.observation.evidence_type.value:
            d.eligible = False
            d.duplicate_of_existing = True
            d.reasons.append("opportunity_already_counted")
        else:
            d.eligible = False
            d.conflicts_with_existing = True
            d.reasons.append("conflicts_with_finalized_evidence_in_opportunity")


def _validate_one(o: Observation, ctx: GateContext) -> GateDecision:
    reasons: list[str] = []
    accepted = True
    t = o.evidence_type.value

    if o.concept_id not in ctx.concept_ids:
        accepted = False
        reasons.append("unknown_concept")
    ok, why = _quote_ok(o.source_quote, ctx.student_message)
    if not ok:
        accepted = False
        reasons.append(why)
    if t in TYPE_CORRECTNESS and o.correctness.value not in TYPE_CORRECTNESS[t]:
        accepted = False
        reasons.append("type_correctness_inconsistent")
    mids = [e.misconception_id for e in o.misconception_events]
    if len(mids) != len(set(mids)):
        accepted = False
        reasons.append("duplicate_misconception_event")
    for e in o.misconception_events:
        if e.misconception_id not in ctx.misconception_concepts:
            accepted = False
            reasons.append(f"unknown_misconception:{e.misconception_id}")
        elif ctx.misconception_concepts[e.misconception_id] != o.concept_id:
            accepted = False
            reasons.append(f"misconception_concept_mismatch:{e.misconception_id}")
        if EXPECTED_SIGNAL.get(t) != e.signal.value:
            accepted = False
            reasons.append(f"signal_inconsistent_with_type:{e.signal.value}/{t}")

    eligible = accepted and t in ("P", "N")
    if eligible:
        if o.attribution.value != "STUDENT_OWN":
            eligible = False
            reasons.append("not_attributable_to_student")
        if t == "P" and o.assistance.value != "NONE_OBSERVED":
            eligible = False
            reasons.append("assistance_policy_blocks_P")
        if t == "P" and ctx.preceding_tutor_message and normalise(o.source_quote) in normalise(ctx.preceding_tutor_message):
            eligible = False
            reasons.append("quote_copied_from_tutor")
        if ctx.opportunity_ref is None:
            eligible = False
            reasons.append("no_opportunity")
    return GateDecision(o, accepted, eligible, reasons)
