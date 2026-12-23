"""Known-fixture tests for app.analysis.stats, cross-checked against SciPy / scikit-learn where possible."""
from __future__ import annotations

import itertools
import math

import pytest
from scipy import stats as sps
from sklearn.metrics import cohen_kappa_score, confusion_matrix, f1_score

from app.analysis import stats as S


def test_exact_permutation_matches_scipy_and_hand_count():
    d = [0.5, 1.0, -0.5, 1.5, 0.0, 2.0, 1.0, -1.0]
    p = S.paired_permutation_test(d)
    ref = sps.permutation_test((d,), lambda x: abs(sum(x) / len(x)), permutation_type="samples",
                               n_resamples=math.inf, alternative="greater").pvalue
    assert p == pytest.approx(ref)
    hand = sum(abs(sum(s * x for s, x in zip(signs, d))) >= abs(sum(d)) - 1e-12
               for signs in itertools.product((1, -1), repeat=len(d))) / 256
    assert p == pytest.approx(hand)


def test_monte_carlo_permutation_is_deterministic_and_close_to_exact():
    d = [0.3, -0.1, 0.4, 0.2, 0.5, -0.2, 0.1, 0.6, 0.3, 0.2, -0.4, 0.5, 0.1, 0.2, 0.3, 0.0, 0.4, -0.1, 0.2, 0.3]
    a = S.paired_permutation_test(d, n_resamples=20_000)
    assert a == S.paired_permutation_test(d, n_resamples=20_000)
    exact = S.paired_permutation_test(d, exact_max_n=20)
    assert abs(a - exact) < 0.005


def test_all_zero_differences_give_p_one():
    assert S.paired_permutation_test([0.0] * 10) == 1.0


def test_bootstrap_ci_contains_mean_and_matches_scipy_roughly():
    d = [0.5, 1.0, -0.5, 1.5, 0.0, 2.0, 1.0, -1.0, 0.5, 0.5]
    m, lo, hi = S.bootstrap_ci(d)
    assert m == pytest.approx(0.55) and lo < m < hi
    ref = sps.bootstrap((d,), lambda x: sum(x) / len(x), n_resamples=10_000, method="percentile",
                        random_state=1).confidence_interval
    assert abs(lo - ref.low) < 0.1 and abs(hi - ref.high) < 0.1


def test_holm_known_values():
    out = S.holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.20})
    assert out["a"]["p_holm"] == pytest.approx(0.04) and out["a"]["reject"]
    assert out["c"]["p_holm"] == pytest.approx(0.09) and not out["c"]["reject"]
    assert out["b"]["p_holm"] == pytest.approx(0.09) and not out["b"]["reject"]   # step-down stops
    assert out["d"]["p_holm"] == pytest.approx(0.20)


def test_kappas_match_sklearn():
    a = ["P", "N", "Z", "P", "U", "N", "P", "W", "Z", "P"]
    b = ["P", "N", "Z", "N", "U", "N", "P", "W", "U", "P"]
    assert S.cohen_kappa(a, b) == pytest.approx(cohen_kappa_score(a, b))
    x = [1, 2, 3, 4, 5, 3, 4, 2, 5, 1]
    y = [1, 3, 3, 4, 4, 2, 4, 2, 5, 2]
    assert S.weighted_kappa(x, y) == pytest.approx(cohen_kappa_score(x, y, weights="quadratic", labels=[1, 2, 3, 4, 5]))
    assert S.weighted_kappa(x, y, weights="linear") == pytest.approx(
        cohen_kappa_score(x, y, weights="linear", labels=[1, 2, 3, 4, 5]))
    assert S.cohen_kappa(["A"] * 4, ["A"] * 4) is None   # undefined -> N/A


def test_macro_f1_and_confusion_match_sklearn():
    labels = ["UNKNOWN", "NEEDS_SUPPORT", "DEVELOPING", "CONFIDENT"]
    t = ["UNKNOWN", "NEEDS_SUPPORT", "DEVELOPING", "CONFIDENT", "DEVELOPING", "NEEDS_SUPPORT", "UNKNOWN"]
    p = ["UNKNOWN", "DEVELOPING", "DEVELOPING", "CONFIDENT", "CONFIDENT", "NEEDS_SUPPORT", "NEEDS_SUPPORT"]
    assert S.macro_f1(t, p, labels) == pytest.approx(f1_score(t, p, labels=labels, average="macro"))
    assert S.confusion(t, p, labels) == confusion_matrix(t, p, labels=labels).tolist()


def test_prf_undefined_is_none_not_zero():
    assert S.prf(0, 0, 0) == {"precision": None, "recall": None, "f1": None}
    assert S.prf(3, 1, 2) == {"precision": 0.75, "recall": 0.6, "f1": pytest.approx(2 * 0.75 * 0.6 / 1.35)}


def test_update_rates_d17_definitions():
    r = S.update_rates([False, False, True, True, True], [True, False, True, False, True])
    assert r == {"false_update_rate": 0.5, "missed_update_rate": pytest.approx(1 / 3)}
    assert S.update_rates([True], [True])["false_update_rate"] is None


def test_binomial_matches_scipy():
    assert S.binomial_greater(18, 40, 0.25) == pytest.approx(sps.binomtest(18, 40, 0.25, alternative="greater").pvalue)
