"""Product spec section 15 lifecycle rules 1-11, at the policy level (v1)."""
from __future__ import annotations

from app.services.mastery_policy import ConceptPolicyState


def ev(i, t, sig=None, mid="M_D10", eligible=True):
    return {"opportunity_id": f"o{i}", "evidence_id": f"E{i}", "eligible": eligible, "evidence_type": t,
            "misconception_events": [] if sig is None else [{"misconception_id": mid, "signal": sig}]}


def status(s, mid="M_D10"):
    m = s.misconceptions.get(mid)
    return None if m is None else (m["status"], m["endorsement_streak"], m["correction_streak"])


def test_rule1_first_endorsement_creates_candidate():
    s = ConceptPolicyState()
    s.apply(ev(1, "N", "ENDORSE"))
    assert status(s) == ("CANDIDATE", 1, 0)
    assert s.last_transitions == [("M_D10", None, "CANDIDATE")]


def test_rule2_second_distinct_endorsement_activates():
    s = ConceptPolicyState()
    s.apply(ev(1, "N", "ENDORSE"))
    s.apply(ev(2, "N", "ENDORSE"))
    assert status(s) == ("ACTIVE", 2, 0)


def test_same_opportunity_endorsement_counts_once():
    s = ConceptPolicyState()
    s.apply(ev(1, "N", "ENDORSE"))
    assert s.apply(ev(1, "N", "ENDORSE")) is False
    assert status(s) == ("CANDIDATE", 1, 0)


def test_rule3_one_correction_retains_status():
    s = ConceptPolicyState()
    for i in (1, 2):
        s.apply(ev(i, "N", "ENDORSE"))
    s.apply(ev(3, "P", "CORRECT"))
    assert status(s) == ("ACTIVE", 0, 1)


def test_rule4_two_corrections_resolve():
    s = ConceptPolicyState()
    for i in (1, 2):
        s.apply(ev(i, "N", "ENDORSE"))
    s.apply(ev(3, "P", "CORRECT"))
    s.apply(ev(4, "P", "CORRECT"))
    assert status(s) == ("RESOLVED", 0, 2)


def test_rules5_6_streak_resets():
    s = ConceptPolicyState()
    for i in (1, 2):
        s.apply(ev(i, "N", "ENDORSE"))
    s.apply(ev(3, "P", "CORRECT"))       # correction resets endorsement streak
    assert status(s) == ("ACTIVE", 0, 1)
    s.apply(ev(4, "N", "ENDORSE"))       # endorsement resets correction streak
    assert status(s) == ("ACTIVE", 1, 0)
    s.apply(ev(5, "P", "CORRECT"))
    assert status(s) == ("ACTIVE", 0, 1)  # needs two consecutive corrections


def test_rule7_unrelated_evidence_changes_neither_streak():
    s = ConceptPolicyState()
    s.apply(ev(1, "N", "ENDORSE"))
    for i, t in enumerate("WVZU", start=2):
        s.apply(ev(i, t))
    s.apply(ev(7, "N", "ENDORSE", mid="M_OTHER"))
    assert status(s) == ("CANDIDATE", 1, 0)


def test_rule8_reopen_after_resolution_with_fresh_streaks():
    s = ConceptPolicyState()
    for i, (t, sig) in enumerate([("N", "ENDORSE"), ("N", "ENDORSE"), ("P", "CORRECT"), ("P", "CORRECT"), ("N", "ENDORSE")]):
        s.apply(ev(i, t, sig))
    assert status(s) == ("CANDIDATE", 1, 0)
    assert s.last_transitions == [("M_D10", "RESOLVED", "CANDIDATE")]


def test_rules9_10_11_non_targeted_positive_or_acknowledgement_does_not_resolve():
    # A tutor's explanation is not student evidence; acknowledgement is Z; an unrelated correct answer is P
    # without a CORRECT signal for this misconception. None of these touch the streaks.
    s = ConceptPolicyState()
    for i in (1, 2):
        s.apply(ev(i, "N", "ENDORSE"))
    s.apply(ev(3, "Z"))
    s.apply(ev(4, "P"))
    s.apply(ev(5, "P"))
    assert status(s) == ("ACTIVE", 2, 0)


def test_ineligible_events_do_not_touch_lifecycle():
    s = ConceptPolicyState()
    s.apply(ev(1, "N", "ENDORSE", eligible=False))
    assert s.misconceptions == {}


def test_reference_behaviour_candidate_can_resolve_without_activation():
    """Preserved v1 behaviour (AUDIT I-06, DECISION_LOG D-003)."""
    s = ConceptPolicyState()
    s.apply(ev(1, "N", "ENDORSE"))
    s.apply(ev(2, "P", "CORRECT"))
    s.apply(ev(3, "P", "CORRECT"))
    assert status(s) == ("RESOLVED", 0, 2)
