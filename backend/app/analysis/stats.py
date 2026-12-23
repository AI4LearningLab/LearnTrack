"""Statistics for D17/D18 (docs/ANALYSIS_PLAN.md). Pure Python, deterministic given a seed.

Cross-checked against SciPy / scikit-learn on known fixtures in tests/test_analysis_stats.py.
Undefined metrics return None and are reported as N/A, never as 0.
"""
from __future__ import annotations

import itertools
import math
import random
from collections import Counter
from collections.abc import Hashable, Sequence

SEED = 20261209


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


# ------------------------------------------------------------------ paired inference
def paired_permutation_test(diffs: Sequence[float], *, n_resamples: int = 100_000, seed: int = SEED,
                            exact_max_n: int = 16) -> float:
    """Two-sided sign-flip test of mean(diffs) == 0.

    Exact enumeration when n <= exact_max_n; otherwise Monte Carlo with p = (k + 1) / (B + 1).
    """
    d = [float(x) for x in diffs]
    if not d:
        raise ValueError("no paired differences")
    obs = abs(mean(d))
    eps = 1e-12
    n = len(d)
    if n <= exact_max_n:
        k = sum(1 for signs in itertools.product((1, -1), repeat=n)
                if abs(sum(s * x for s, x in zip(signs, d)) / n) >= obs - eps)
        return k / 2 ** n
    rng = random.Random(seed)
    k = 0
    for _ in range(n_resamples):
        if abs(sum(x if rng.random() < 0.5 else -x for x in d) / n) >= obs - eps:
            k += 1
    return (k + 1) / (n_resamples + 1)


def bootstrap_ci(diffs: Sequence[float], *, n_resamples: int = 10_000, seed: int = SEED,
                 level: float = 0.95) -> tuple[float, float, float]:
    """(mean, lower, upper): percentile bootstrap over scenarios."""
    d = [float(x) for x in diffs]
    if not d:
        raise ValueError("no paired differences")
    rng = random.Random(seed)
    n = len(d)
    means = sorted(sum(d[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_resamples))
    alpha = (1 - level) / 2
    lo = means[int(math.floor(alpha * (n_resamples - 1)))]
    hi = means[int(math.ceil((1 - alpha) * (n_resamples - 1)))]
    return mean(d), lo, hi


def holm(pvalues: dict[str, float], alpha: float = 0.05) -> dict[str, dict]:
    """Holm-Bonferroni step-down. Returns adjusted p (monotone, capped at 1) and reject flags."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    out, running, stop = {}, 0.0, False
    for i, (name, p) in enumerate(items):
        adj = min(1.0, (m - i) * p)
        running = max(running, adj)
        reject = (not stop) and p <= alpha / (m - i)
        if not reject:
            stop = True
        out[name] = {"p": p, "p_holm": running, "reject": reject}
    return out


# ------------------------------------------------------------------ agreement
def cohen_kappa(a: Sequence[Hashable], b: Sequence[Hashable]) -> float | None:
    if len(a) != len(b) or not a:
        raise ValueError("need two equal-length, non-empty label sequences")
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n ** 2
    return None if pe == 1 else (po - pe) / (1 - pe)


def weighted_kappa(a: Sequence[int], b: Sequence[int], categories: Sequence[int] = (1, 2, 3, 4, 5),
                   weights: str = "quadratic") -> float | None:
    if len(a) != len(b) or not a:
        raise ValueError("need two equal-length, non-empty rating sequences")
    idx = {c: i for i, c in enumerate(categories)}
    k, n = len(categories), len(a)
    obs = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[idx[x]][idx[y]] += 1
    ra = [sum(row) for row in obs]
    rb = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    p = 2 if weights == "quadratic" else 1
    w = [[(abs(i - j) / (k - 1)) ** p for j in range(k)] for i in range(k)]
    num = sum(w[i][j] * obs[i][j] for i in range(k) for j in range(k))
    den = sum(w[i][j] * ra[i] * rb[j] / n for i in range(k) for j in range(k))
    return None if den == 0 else 1 - num / den


def percent_agreement(a: Sequence[Hashable], b: Sequence[Hashable]) -> float:
    return sum(x == y for x, y in zip(a, b)) / len(a)


# ------------------------------------------------------------------ classification metrics
def prf(tp: int, fp: int, fn: int) -> dict[str, float | None]:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = (2 * p * r / (p + r)) if p is not None and r is not None and (p + r) > 0 else (0.0 if p == 0 or r == 0 else None)
    return {"precision": p, "recall": r, "f1": f}


def confusion(y_true: Sequence[Hashable], y_pred: Sequence[Hashable], labels: Sequence[Hashable]) -> list[list[int]]:
    idx = {l: i for i, l in enumerate(labels)}
    mat = [[0] * len(labels) for _ in labels]
    for t, p in zip(y_true, y_pred):
        mat[idx[t]][idx[p]] += 1
    return mat


def macro_f1(y_true: Sequence[Hashable], y_pred: Sequence[Hashable], labels: Sequence[Hashable]) -> float | None:
    """Mean per-class F1 over classes present in y_true or y_pred (undefined classes skipped)."""
    f1s = []
    for c in labels:
        tp = sum(t == c and p == c for t, p in zip(y_true, y_pred))
        fp = sum(t != c and p == c for t, p in zip(y_true, y_pred))
        fn = sum(t == c and p != c for t, p in zip(y_true, y_pred))
        if tp + fp + fn == 0:
            continue
        f1s.append(prf(tp, fp, fn)["f1"] or 0.0)
    return mean(f1s) if f1s else None


def accuracy(y_true: Sequence[Hashable], y_pred: Sequence[Hashable]) -> float | None:
    return sum(t == p for t, p in zip(y_true, y_pred)) / len(y_true) if y_true else None


def update_rates(should_change: Sequence[bool], did_change: Sequence[bool]) -> dict[str, float | None]:
    """D17: false-update rate = unsupported updates / opportunities that should not change mastery;
    missed-update rate = missed eligible opportunities / eligible opportunities."""
    no = [d for s, d in zip(should_change, did_change) if not s]
    yes = [d for s, d in zip(should_change, did_change) if s]
    return {"false_update_rate": (sum(no) / len(no)) if no else None,
            "missed_update_rate": (sum(not d for d in yes) / len(yes)) if yes else None}


def binomial_greater(k: int, n: int, p0: float) -> float:
    """Exact one-sided P(X >= k) for X ~ Bin(n, p0) (blinding check: guesses better than chance)."""
    return sum(math.comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(k, n + 1))
