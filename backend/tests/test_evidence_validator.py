"""Evidence Validation Gate: every rejection / ineligibility reason has a test (no DB, no LLM)."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.services.evidence_schemas import AnalyzerOutput, Observation
from app.services.evidence_validator import GateContext, validate_observations

MSG = "Yes, the midpoint still tells us which half to discard even when the array is unsorted."
TUTOR = "Can ordinary binary search locate every value in an unsorted array? Explain."


def ctx(**kw) -> GateContext:
    base = dict(domain_id="DSA", student_message=MSG, preceding_tutor_message=TUTOR,
                concept_ids=frozenset({"D10", "D09", "P02"}),
                misconception_concepts={"M_D10": "D10", "M_P02": "P02"}, opportunity_ref="opp-1")
    base.update(kw)
    return GateContext(**base)


def obs(**kw) -> Observation:
    base = dict(concept_id="D10", correctness="INCORRECT", evidence_type="N", assistance="NONE_OBSERVED",
                task_difficulty="BASIC", attribution="STUDENT_OWN",
                source_quote="the midpoint still tells us which half to discard",
                reason="claims binary search works unsorted", misconception_events=[
                    {"misconception_id": "M_D10", "signal": "ENDORSE"}])
    base.update(kw)
    return Observation.model_validate(base)


def one(o, c=None):
    [d] = validate_observations([o], c or ctx())
    return d


def test_valid_n_is_accepted_eligible_decisive():
    d = one(obs())
    assert d.accepted and d.eligible and d.is_decisive and d.reasons == []


@pytest.mark.parametrize("kw,reason", [
    (dict(concept_id="D99"), "unknown_concept"),
    (dict(source_quote="   "), "empty_quote"),
    (dict(source_quote="binary search is always correct"), "quote_not_in_student_message"),
    (dict(source_quote="midpoint still"), "quote_too_short"),
    (dict(correctness="CORRECT"), "type_correctness_inconsistent"),
    (dict(misconception_events=[{"misconception_id": "M_D10", "signal": "ENDORSE"}] * 2), "duplicate_misconception_event"),
    (dict(misconception_events=[{"misconception_id": "M_X", "signal": "ENDORSE"}]), "unknown_misconception:M_X"),
    (dict(misconception_events=[{"misconception_id": "M_P02", "signal": "ENDORSE"}]), "misconception_concept_mismatch:M_P02"),
    (dict(misconception_events=[{"misconception_id": "M_D10", "signal": "CORRECT"}]), "signal_inconsistent_with_type:CORRECT/N"),
])
def test_rejections(kw, reason):
    d = one(obs(**kw))
    assert not d.accepted and not d.eligible and not d.is_decisive
    assert reason in d.reasons


def test_quote_normalisation_whitespace_case_and_curly_quotes():
    c = ctx(student_message="It’s   O(LOG n) because   we halve")
    d = one(obs(source_quote="it's o(log n) because", misconception_events=[]), c)
    assert d.accepted


def test_w_with_misconception_signal_rejected():
    d = one(obs(evidence_type="W", correctness="CORRECT", misconception_events=[{"misconception_id": "M_D10", "signal": "CORRECT"}]))
    assert not d.accepted and "signal_inconsistent_with_type:CORRECT/W" in d.reasons


@pytest.mark.parametrize("t,corr", [("W", "CORRECT"), ("V", "INCORRECT"), ("Z", "NOT_ASSESSED"), ("U", "MIXED")])
def test_non_decisive_types_accepted_but_not_eligible(t, corr):
    d = one(obs(evidence_type=t, correctness=corr, misconception_events=[]))
    assert d.accepted and not d.eligible and not d.is_decisive


@pytest.mark.parametrize("kw,reason", [
    (dict(attribution="QUOTING_OTHER"), "not_attributable_to_student"),
    (dict(attribution="UNCLEAR"), "not_attributable_to_student"),
])
def test_attribution_blocks_eligibility(kw, reason):
    d = one(obs(**kw))
    assert d.accepted and not d.eligible and reason in d.reasons


@pytest.mark.parametrize("assistance", ["HINT", "ANSWER_GIVEN", "UNKNOWN"])
def test_assistance_blocks_p_but_not_n(assistance):
    p = one(obs(evidence_type="P", correctness="CORRECT", assistance=assistance, misconception_events=[]))
    assert p.accepted and not p.eligible and "assistance_policy_blocks_P" in p.reasons
    n = one(obs(assistance=assistance))
    assert n.eligible


def test_p_quote_copied_from_tutor():
    c = ctx(student_message="ordinary binary search locate every value, that is my answer")
    d = one(obs(evidence_type="P", correctness="CORRECT", source_quote="ordinary binary search locate every value",
                misconception_events=[]), c)
    assert d.accepted and not d.eligible and "quote_copied_from_tutor" in d.reasons


def test_no_opportunity_blocks_eligibility():
    d = one(obs(), ctx(opportunity_ref=None))
    assert d.accepted and not d.eligible and "no_opportunity" in d.reasons


def test_batch_conflict_collapses_to_u():
    msg = "I think the midpoint works when the array is unsorted but wait, actually it needs a sorted array"
    c = ctx(student_message=msg)
    a = obs(source_quote="midpoint works when the array is unsorted")
    b = obs(evidence_type="P", correctness="CORRECT", source_quote="actually it needs a sorted array", misconception_events=[])
    da, db = validate_observations([a, b], c)
    for d in (da, db):
        assert d.accepted and not d.eligible and d.collapsed_to_u
        assert "conflicting_decisive_evidence_in_opportunity" in d.reasons


def test_batch_duplicate_same_type_keeps_first():
    da, db = validate_observations([obs(), obs(source_quote="even when the array is unsorted")], ctx())
    assert da.is_decisive and not db.is_decisive and "duplicate_in_opportunity" in db.reasons


def test_different_concepts_in_one_turn_both_decisive():
    msg = MSG + " Also the last index of an array of length n is n."
    o2 = obs(concept_id="P02", source_quote="last index of an array of length n is n",
             misconception_events=[{"misconception_id": "M_P02", "signal": "ENDORSE"}])
    da, db = validate_observations([obs(), o2], ctx(student_message=msg))
    assert da.is_decisive and db.is_decisive


def test_against_finalized_same_type_and_conflict():
    d = one(obs(), ctx(finalized_decisive={"D10": "N"}))
    assert not d.is_decisive and d.duplicate_of_existing and "opportunity_already_counted" in d.reasons
    d = one(obs(evidence_type="P", correctness="CORRECT", misconception_events=[]), ctx(finalized_decisive={"D10": "N"}))
    assert not d.is_decisive and d.conflicts_with_existing
    assert "conflicts_with_finalized_evidence_in_opportunity" in d.reasons


def test_schema_forbids_llm_supplied_ids_and_eligibility():
    for extra in ({"opportunity_id": "x"}, {"eligible": True}, {"student_id": "s"}, {"mastery": "CONFIDENT"}):
        with pytest.raises(ValidationError):
            obs(**extra)
    with pytest.raises(ValidationError):
        AnalyzerOutput.model_validate({"intent": "OTHER", "target_concept_ids": [], "starts_new_task": False,
                                       "observations": [], "unclassified_misconceptions": [], "mastery": {}})
