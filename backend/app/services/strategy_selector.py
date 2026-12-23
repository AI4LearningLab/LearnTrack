"""Strategy selector (PDF D10-D11, product spec section 17). Backend-enforced priority order.

strategy-v1 (DECISION_LOG D-044). The FIRST applicable rule wins; within a rule, targets are tried
in the analyzer's order:
 1 DIRECT_EXPLANATION       intent == FACTUAL_LOOKUP (narrow definition, D-020)
 2 MISCONCEPTION_REPAIR     an ACTIVE (established) misconception on a target concept
 3 PREREQUISITE_REMEDIATION a prerequisite of a target with OBSERVED_WEAKNESS (own evidence)
 4 DIAGNOSTIC_QUESTION      target state has conflicting evidence, or a CANDIDATE misconception on a
                            target (clarify; never present a candidate as a confirmed belief)
 5 SCAFFOLD_HEAVY           target NEEDS_SUPPORT
 6 FADE_SUPPORT             target CONFIDENT with REPEATED evidence
 7 GUIDED_PRACTICE          default (also when no target concept was identified)
Assessment constraints are NOT part of this order; they apply independently in the common policy.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .learner_snapshot import LearnerSnapshot
from .prerequisite_reasoner import PrerequisiteContext

STRATEGY_POLICY_VERSION = "strategy-v1"
STRATEGIES = ("DIRECT_EXPLANATION", "MISCONCEPTION_REPAIR", "PREREQUISITE_REMEDIATION", "DIAGNOSTIC_QUESTION",
              "SCAFFOLD_HEAVY", "FADE_SUPPORT", "GUIDED_PRACTICE")
TASK_POSING = ("DIAGNOSTIC_QUESTION", "GUIDED_PRACTICE")  # open a TUTOR_TASK opportunity in live mode (D-037)


@dataclass(frozen=True)
class QueryAnalysis:
    """What the current query is about. In replay this comes from analysing the final query WITHOUT
    committing its evidence (B3 pre-query state stays untouched)."""

    intent: str | None
    target_concept_ids: tuple[str, ...]   # qualified
    source: str = "analyzer"              # analyzer | unavailable


@dataclass(frozen=True)
class StrategyDecision:
    strategy: str
    target_concept: str | None
    supporting_concepts: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    rationale: str
    rule: int
    policy_version: str = STRATEGY_POLICY_VERSION
    considered: tuple[str, ...] = field(default=())

    def as_dict(self) -> dict:
        return {"strategy": self.strategy, "target_concept": self.target_concept,
                "supporting_concepts": list(self.supporting_concepts), "evidence_ids": list(self.evidence_ids),
                "rationale": self.rationale, "rule": self.rule, "policy_version": self.policy_version}


def select_strategy(query: QueryAnalysis, snapshot: LearnerSnapshot,
                    prereqs: dict[str, PrerequisiteContext]) -> StrategyDecision:
    targets = list(query.target_concept_ids)
    first = targets[0] if targets else None

    if query.intent == "FACTUAL_LOOKUP":
        return StrategyDecision("DIRECT_EXPLANATION", first, (), (), "Straightforward factual request.", 1)

    for t in targets:
        active = snapshot.misconceptions_for(t, ("ACTIVE",))
        if active:
            ev = tuple(e for x in active for e in x.evidence_ids)
            return StrategyDecision("MISCONCEPTION_REPAIR", t, (), ev,
                                    f"Established misconception(s) {', '.join(x.misconception_id for x in active)} on {t}.", 2)

    for t in targets:
        ctx = prereqs.get(t)
        if ctx and ctx.weaknesses:
            sup = tuple(f.concept_id for f in ctx.weaknesses)
            ev = tuple(e for f in ctx.weaknesses for e in f.evidence_ids)
            return StrategyDecision("PREREQUISITE_REMEDIATION", t, sup, ev,
                                    f"Prerequisite difficulty observed on {', '.join(sup)} for target {t}.", 3)

    for t in targets:
        st = snapshot.state(t)
        cand = snapshot.misconceptions_for(t, ("CANDIDATE",))
        if st.conflict or cand:
            why = "conflicting recent evidence" if st.conflict else \
                f"unconfirmed candidate misconception(s) {', '.join(x.misconception_id for x in cand)}"
            ev = st.evidence_ids + tuple(e for x in cand for e in x.evidence_ids)
            return StrategyDecision("DIAGNOSTIC_QUESTION", t, (), ev, f"Clarification needed on {t}: {why}.", 4)

    for t in targets:
        st = snapshot.state(t)
        if st.mastery == "NEEDS_SUPPORT":
            return StrategyDecision("SCAFFOLD_HEAVY", t, (), st.evidence_ids, f"{t} needs support.", 5)

    for t in targets:
        st = snapshot.state(t)
        if st.mastery == "CONFIDENT" and st.evidence_sufficiency == "REPEATED":
            return StrategyDecision("FADE_SUPPORT", t, (), st.evidence_ids,
                                    f"Repeated positive demonstrations on {t}.", 6)

    why = "No target concept identified." if not targets else "No higher-priority trigger applies."
    return StrategyDecision("GUIDED_PRACTICE", first, (), (), why, 7)
