"""Versioned, deterministic learner-state policies over validated, finalized events.

`v1` reproduces research/reference_policy/policy_reference.py exactly (including its validation
errors, duplicate-opportunity handling and misconception lifecycle). Exactness is proven by
differential tests against the unmodified reference (tests/test_mastery_policy.py).

`v1-w1` and `v1-w3` are SEPARATE policy versions for the dev-only window sensitivity analysis
(DECISION_LOG D-005, D-036). Their derivation tables were written in Stage 2, before any dev run:

  v1-w1 (last 1 decisive event):  none -> UNKNOWN/NONE/False;  P -> DEVELOPING/LIMITED/False;
                                   N -> NEEDS_SUPPORT/LIMITED/False.  (A single observation is never
                                   REPEATED, so w1 can never yield CONFIDENT.)
  v1-w3 (last up to 3 events):     fewer than 3 events -> the v1 (w=2) table on those events;
                                   P,P,P -> CONFIDENT/REPEATED/False;  N,N,N -> NEEDS_SUPPORT/REPEATED/False;
                                   any mix of P and N -> DEVELOPING/LIMITED/True.

The misconception lifecycle is identical across these versions.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Callable

EVIDENCE_TYPES = frozenset({"P", "N", "W", "V", "Z", "U"})
EXPECTED_SIGNAL = {"P": "CORRECT", "N": "ENDORSE"}

Derived = tuple[str, str, bool]  # (mastery, sufficiency, conflict)


class PolicyInputError(ValueError):
    """Raised for events the reference policy rejects; state is left unchanged."""


def derive_w2(types: list[str]) -> Derived:
    """Verbatim logic of the reference `State.derive`."""
    v = types
    if not v:
        return "UNKNOWN", "NONE", False
    if v == ["P", "P"]:
        return "CONFIDENT", "REPEATED", False
    if v == ["N", "N"]:
        return "NEEDS_SUPPORT", "REPEATED", False
    if v == ["N"]:
        return "NEEDS_SUPPORT", "LIMITED", False
    return "DEVELOPING", "LIMITED", len(v) == 2 and v[0] != v[1]


def derive_w1(types: list[str]) -> Derived:
    if not types:
        return "UNKNOWN", "NONE", False
    return ("DEVELOPING", "LIMITED", False) if types[-1] == "P" else ("NEEDS_SUPPORT", "LIMITED", False)


def derive_w3(types: list[str]) -> Derived:
    if len(types) < 3:
        return derive_w2(types)
    if types == ["P", "P", "P"]:
        return "CONFIDENT", "REPEATED", False
    if types == ["N", "N", "N"]:
        return "NEEDS_SUPPORT", "REPEATED", False
    return "DEVELOPING", "LIMITED", True


@dataclass(frozen=True)
class PolicySpec:
    version: str
    window: int
    derive: Callable[[list[str]], Derived]


POLICIES: dict[str, PolicySpec] = {
    "v1": PolicySpec("v1", 2, derive_w2),
    "v1-w1": PolicySpec("v1-w1", 1, derive_w1),
    "v1-w3": PolicySpec("v1-w3", 3, derive_w3),
}


def get_policy(version: str) -> PolicySpec:
    try:
        return POLICIES[version]
    except KeyError:
        raise ValueError(f"unknown policy version {version!r}; known: {sorted(POLICIES)}") from None


@dataclass
class ConceptPolicyState:
    """Per (learner, domain, concept) policy state. Mirrors the reference `State`."""

    policy: PolicySpec = field(default_factory=lambda: POLICIES["v1"])
    recent_decisive: list[dict] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    misconceptions: dict[str, dict] = field(default_factory=dict)
    # Lifecycle transitions produced by the last apply(): (mid, previous_status|None, new_status)
    last_transitions: list[tuple[str, str | None, str]] = field(default_factory=list)

    def apply(self, event: dict) -> bool:
        """Apply one finalized event. Returns True iff it counted as a decisive observation.

        Validation order and error conditions follow the reference exactly; on error nothing changes.
        """
        self.last_transitions = []
        sign = event["evidence_type"]
        if sign not in EVIDENCE_TYPES:
            raise PolicyInputError("unknown evidence type")
        signals = event.get("misconception_events", [])
        expected = EXPECTED_SIGNAL.get(sign)
        mids = [s["misconception_id"] for s in signals]
        if len(mids) != len(set(mids)) or any(s["signal"] != expected or expected is None for s in signals):
            raise PolicyInputError("inconsistent misconception signal")
        if not event.get("eligible") or sign not in ("P", "N"):
            return False
        key = event["opportunity_id"]
        if not key:
            raise PolicyInputError("opportunity required")
        if key in self.seen:
            return False
        self.seen.add(key)
        entry = {"type": sign, "opportunity_id": key, "evidence_id": event["evidence_id"]}
        self.recent_decisive = (self.recent_decisive + [entry])[-self.policy.window:]
        for s in signals:
            self._apply_signal(s["misconception_id"], s["signal"])
        return True

    def _apply_signal(self, mid: str, signal: str) -> None:
        before = self.misconceptions.get(mid, {}).get("status")
        if signal == "ENDORSE":
            m = self.misconceptions.setdefault(mid, {"status": "CANDIDATE", "endorsement_streak": 0, "correction_streak": 0})
            if m["status"] == "RESOLVED":
                m.update(status="CANDIDATE", endorsement_streak=0, correction_streak=0)
            m["endorsement_streak"] += 1
            m["correction_streak"] = 0
            if m["endorsement_streak"] >= 2:
                m["status"] = "ACTIVE"
        elif mid in self.misconceptions:
            m = self.misconceptions[mid]
            if m["status"] in ("CANDIDATE", "ACTIVE"):
                m["endorsement_streak"] = 0
                m["correction_streak"] += 1
                if m["correction_streak"] >= 2:
                    m["status"] = "RESOLVED"
        after = self.misconceptions.get(mid, {}).get("status")
        if after is not None:
            self.last_transitions.append((mid, before, after))

    def derive(self) -> Derived:
        return self.policy.derive([e["type"] for e in self.recent_decisive])

    def snapshot(self) -> dict:
        mastery, sufficiency, conflict = self.derive()
        return {
            "policy_version": self.policy.version,
            "mastery": mastery,
            "evidence_sufficiency": sufficiency,
            "conflict": conflict,
            "recent_decisive": copy.deepcopy(self.recent_decisive),
            "misconceptions": copy.deepcopy(self.misconceptions),
        }


def replay(events: list[dict], version: str = "v1") -> ConceptPolicyState:
    """Rebuild a concept state from authoritative events in chronological order."""
    state = ConceptPolicyState(policy=get_policy(version))
    for e in events:
        state.apply(e)
    return state
