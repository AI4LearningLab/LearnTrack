"""v1 must equal the unmodified reference policy; w1/w3 follow their documented tables."""
from __future__ import annotations

import importlib.util
import itertools
import random

import pytest

from app.services.mastery_policy import (
    ConceptPolicyState,
    PolicyInputError,
    derive_w1,
    derive_w3,
    get_policy,
    replay,
)
from tests.conftest import REPO

_spec = importlib.util.spec_from_file_location("policy_reference", REPO / "research" / "reference_policy" / "policy_reference.py")
ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ref)

# Event alphabet: every evidence type x eligibility x signals (valid and invalid) x opportunity reuse.
SIGNALS = [
    [],
    [{"misconception_id": "M1", "signal": "ENDORSE"}],
    [{"misconception_id": "M1", "signal": "CORRECT"}],
    [{"misconception_id": "M2", "signal": "ENDORSE"}],
    [{"misconception_id": "M2", "signal": "CORRECT"}],
    [{"misconception_id": "M1", "signal": "ENDORSE"}, {"misconception_id": "M1", "signal": "ENDORSE"}],  # dup -> error
]
ALPHABET = [
    (t, elig, sig_i, reuse)
    for t in "PNWVZU"
    for elig in (True, False)
    for sig_i in range(len(SIGNALS))
    for reuse in (False, True)
]


def _events(seq):
    out = []
    for i, (t, elig, sig_i, reuse) in enumerate(seq):
        opp = "o0" if reuse else f"o{i + 1}"
        out.append({"opportunity_id": opp, "evidence_id": f"E{i}", "eligible": elig, "evidence_type": t,
                    "misconception_events": [dict(s) for s in SIGNALS[sig_i]]})
    return out


def _run_both(events):
    r, o = ref.State(), ConceptPolicyState()
    trace = []
    for e in events:
        res = []
        for s in (r, o):
            try:
                res.append(("ok", s.apply(dict(e, misconception_events=[dict(x) for x in e["misconception_events"]]))))
            except ValueError as exc:  # PolicyInputError subclasses ValueError, like the reference
                res.append(("err", str(exc)))
        trace.append(tuple(res))
    return r, o, trace


def _assert_same(r, o, trace):
    for a, b in trace:
        assert a == b
    assert r.derive() == o.derive()
    assert r.recent_decisive == o.recent_decisive
    assert r.seen == o.seen
    assert r.misconceptions == o.misconceptions


def test_policy_input_error_is_a_valueerror():
    assert issubclass(PolicyInputError, ValueError)


@pytest.mark.parametrize("length", [1, 2, 3])
def test_v1_equals_reference_exhaustively(length):
    n = 0
    for seq in itertools.product(ALPHABET, repeat=length):
        r, o, trace = _run_both(_events(seq))
        _assert_same(r, o, trace)
        n += 1
    assert n == len(ALPHABET) ** length  # 144, 20,736, 2,985,984 sequences


def test_v1_equals_reference_on_long_random_sequences():
    rng = random.Random(20261209)
    for _ in range(20_000):
        seq = [rng.choice(ALPHABET) for _ in range(rng.randint(4, 12))]
        _assert_same(*_run_both(_events(seq)))


def test_reference_216_table_through_v1():
    from tests.conftest import REPO as _R  # noqa: F401

    for seq in itertools.product("PNWVZU", repeat=3):
        s = ConceptPolicyState()
        for i, t in enumerate(seq):
            s.apply({"opportunity_id": str(i), "evidence_id": f"E{i}", "eligible": True, "evidence_type": t, "misconception_events": []})
        r = ref.State()
        for i, t in enumerate(seq):
            r.apply({"opportunity_id": str(i), "evidence_id": f"E{i}", "eligible": True, "evidence_type": t, "misconception_events": []})
        assert s.derive() == r.derive()


def test_w1_table():
    assert derive_w1([]) == ("UNKNOWN", "NONE", False)
    for hist in itertools.product("PN", repeat=3):
        for k in range(1, 4):
            last = list(hist[:k])
            expected = ("DEVELOPING", "LIMITED", False) if last[-1] == "P" else ("NEEDS_SUPPORT", "LIMITED", False)
            assert derive_w1(last) == expected


def test_w3_table():
    assert derive_w3(["P", "P", "P"]) == ("CONFIDENT", "REPEATED", False)
    assert derive_w3(["N", "N", "N"]) == ("NEEDS_SUPPORT", "REPEATED", False)
    for seq in itertools.product("PN", repeat=3):
        if len(set(seq)) == 2:
            assert derive_w3(list(seq)) == ("DEVELOPING", "LIMITED", True)
    for k in (0, 1, 2):  # shorter histories use the v1 table
        for seq in itertools.product("PN", repeat=k):
            assert derive_w3(list(seq)) == ref.State.derive(type("S", (), {"recent_decisive": [{"type": t} for t in seq]})())


@pytest.mark.parametrize("version,window", [("v1", 2), ("v1-w1", 1), ("v1-w3", 3)])
def test_window_versions_keep_last_n(version, window):
    events = [{"opportunity_id": f"o{i}", "evidence_id": f"E{i}", "eligible": True, "evidence_type": t, "misconception_events": []}
              for i, t in enumerate("PNPPN")]
    s = replay(events, version)
    assert [e["type"] for e in s.recent_decisive] == list("PNPPN")[-window:]


def test_unknown_version_rejected():
    with pytest.raises(ValueError):
        get_policy("v2")


def test_misconception_lifecycle_identical_across_window_versions():
    events = [{"opportunity_id": f"o{i}", "evidence_id": f"E{i}", "eligible": True, "evidence_type": t,
               "misconception_events": [{"misconception_id": "M", "signal": s}]}
              for i, (t, s) in enumerate([("N", "ENDORSE"), ("N", "ENDORSE"), ("P", "CORRECT"), ("P", "CORRECT")])]
    assert {v: replay(events, v).misconceptions for v in ("v1", "v1-w1", "v1-w3")} == {
        v: {"M": {"status": "RESOLVED", "endorsement_streak": 0, "correction_streak": 2}} for v in ("v1", "v1-w1", "v1-w3")
    }
