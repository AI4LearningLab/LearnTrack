"""Prerequisite reasoner (D09) and strategy selector (D10-D11) on hand-built snapshots. Pure, no DB."""
from __future__ import annotations

import pytest

from app.graph.memory import InMemoryGraphRepository
from app.services.learner_snapshot import ConceptStateView, LearnerSnapshot, MisconceptionView
from app.services.prerequisite_reasoner import reason
from app.services.strategy_selector import STRATEGIES, QueryAnalysis, select_strategy


@pytest.fixture(scope="module")
def graph(loaded):
    g = InMemoryGraphRepository()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    return g


def st(cid, mastery, suff="LIMITED", conflict=False, ev=("e1",)):
    return ConceptStateView(f"DSA:{cid}", mastery, suff, conflict, ev)


def snap(*states, mis=()):
    return LearnerSnapshot("DSA", {s.concept_id: s for s in states}, tuple(mis))


def mc(cid, status, ev=("m1",)):
    return MisconceptionView(f"DSA:M_{cid}", f"DSA:{cid}", status, ev)


def decide(graph, s, intent="DEBUGGING", targets=("D11",)):
    q = QueryAnalysis(intent, tuple(f"DSA:{t}" for t in targets))
    return select_strategy(q, s, {t: reason(graph, s, t) for t in q.target_concept_ids})


# ------------------------------------------------------------------ reasoner
def test_pdf_d09_worked_example(graph):
    """D11 index-n error: P02 weakness relevant; D10 CONFIDENT not retaught; P01 UNKNOWN not weak."""
    s = snap(st("P02", "NEEDS_SUPPORT", "REPEATED"), st("D10", "CONFIDENT", "REPEATED"))
    ctx = reason(graph, s, "DSA:D11")
    cats = {f.concept_id: f.category for f in ctx.findings}
    assert cats["DSA:P02"] == "OBSERVED_WEAKNESS"
    assert cats["DSA:D10"] == "DEMONSTRATED"
    assert cats["DSA:P01"] == "UNKNOWN"
    assert [f.concept_id for f in ctx.weaknesses] == ["DSA:P02"]
    assert ctx.task_scopes == ("ITERATIVE_ARRAY_IMPLEMENTATION",)


def test_target_difficulty_never_propagates_to_prerequisites(graph):
    s = snap(st("D11", "NEEDS_SUPPORT", "REPEATED"))
    ctx = reason(graph, s, "DSA:D11")
    assert ctx.weaknesses == () and all(f.category == "UNKNOWN" for f in ctx.findings)
    assert decide(graph, s).strategy == "SCAFFOLD_HEAVY"


def test_two_hop_prerequisite_respects_depth_budget(graph):
    s = snap(st("P01", "NEEDS_SUPPORT"))
    assert "DSA:P01" in [f.concept_id for f in reason(graph, s, "DSA:D09", max_depth=2).weaknesses]
    assert reason(graph, s, "DSA:D09", max_depth=1).weaknesses == ()
    f = next(f for f in reason(graph, s, "DSA:D09").findings if f.concept_id == "DSA:P01")
    assert f.hops == 2 and f.via == ("DSA:D02",)


def test_concept_without_prerequisites(graph):
    ctx = reason(graph, snap(), "DSA:D04")
    assert ctx.findings == () and "no prerequisites" in ctx.rationale


def test_conflicting_and_partial_prerequisites_are_not_weaknesses(graph):
    s = snap(st("P02", "DEVELOPING", conflict=True), st("D10", "DEVELOPING"))
    cats = {f.concept_id: f.category for f in reason(graph, s, "DSA:D11").findings}
    assert cats["DSA:P02"] == "CONFLICTING" and cats["DSA:D10"] == "PARTIAL"


# ------------------------------------------------------------------ strategy priority
def test_factual_lookup_wins_over_everything(graph):
    s = snap(st("D11", "NEEDS_SUPPORT"), st("P02", "NEEDS_SUPPORT"), mis=[mc("D11", "ACTIVE")])
    d = decide(graph, s, intent="FACTUAL_LOOKUP")
    assert d.strategy == "DIRECT_EXPLANATION" and d.rule == 1


def test_active_target_misconception_beats_prerequisite_weakness(graph):
    s = snap(st("D11", "NEEDS_SUPPORT"), st("P02", "NEEDS_SUPPORT"), mis=[mc("D11", "ACTIVE", ("a", "b"))])
    d = decide(graph, s)
    assert d.strategy == "MISCONCEPTION_REPAIR" and d.evidence_ids == ("a", "b") and d.target_concept == "DSA:D11"


def test_prerequisite_weakness_beats_diagnostic(graph):
    s = snap(st("D11", "DEVELOPING", conflict=True), st("P02", "NEEDS_SUPPORT", ev=("p",)))
    d = decide(graph, s)
    assert d.strategy == "PREREQUISITE_REMEDIATION" and d.supporting_concepts == ("DSA:P02",) and d.evidence_ids == ("p",)


def test_prerequisite_misconception_routes_to_remediation_not_repair(graph):
    s = snap(st("P02", "NEEDS_SUPPORT", "REPEATED"), mis=[mc("P02", "ACTIVE")])
    assert decide(graph, s).strategy == "PREREQUISITE_REMEDIATION"


def test_unknown_prerequisite_never_forces_remediation(graph):
    d = decide(graph, snap())
    assert d.strategy == "GUIDED_PRACTICE"


@pytest.mark.parametrize("state,mis,expected", [
    (st("D11", "DEVELOPING", conflict=True), [], "DIAGNOSTIC_QUESTION"),
    (st("D11", "DEVELOPING"), [mc("D11", "CANDIDATE")], "DIAGNOSTIC_QUESTION"),
    (st("D11", "NEEDS_SUPPORT", "LIMITED"), [], "SCAFFOLD_HEAVY"),
    (st("D11", "CONFIDENT", "REPEATED"), [], "FADE_SUPPORT"),
    (st("D11", "DEVELOPING"), [], "GUIDED_PRACTICE"),
    (st("D11", "UNKNOWN", "NONE", ev=()), [], "GUIDED_PRACTICE"),
    (st("D11", "CONFIDENT", "REPEATED"), [mc("D11", "RESOLVED")], "FADE_SUPPORT"),
])
def test_rules_4_to_7(graph, state, mis, expected):
    assert decide(graph, snap(state, mis=mis)).strategy == expected


def test_candidate_misconception_is_clarified_not_repaired(graph):
    d = decide(graph, snap(st("D11", "NEEDS_SUPPORT"), mis=[mc("D11", "CANDIDATE")]))
    assert d.strategy == "DIAGNOSTIC_QUESTION" and "unconfirmed" in d.rationale


def test_no_target_identified_defaults_to_guided_practice(graph):
    d = select_strategy(QueryAnalysis("CONCEPT_EXPLANATION", ()), snap(st("D11", "NEEDS_SUPPORT")), {})
    assert d.strategy == "GUIDED_PRACTICE" and d.target_concept is None


def test_priority_scans_all_targets_before_lower_rules(graph):
    s = snap(st("D10", "NEEDS_SUPPORT"), mis=[mc("D15", "ACTIVE")])
    d = decide(graph, s, targets=("D10", "D15"))
    assert d.strategy == "MISCONCEPTION_REPAIR" and d.target_concept == "DSA:D15"


def test_every_decision_records_required_fields(graph):
    d = decide(graph, snap(st("P02", "NEEDS_SUPPORT")))
    rec = d.as_dict()
    assert set(rec) >= {"strategy", "target_concept", "supporting_concepts", "evidence_ids", "rationale",
                        "policy_version"} and rec["policy_version"] == "strategy-v1"
    assert d.strategy in STRATEGIES
