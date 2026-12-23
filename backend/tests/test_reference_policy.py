"""Runs the supplied reference tests unmodified (research/reference_policy/) and checks that the
preserved copies are byte-identical to the original pack."""
from __future__ import annotations

import hashlib
import importlib
import sys
import unittest

from tests.conftest import PACK, REPO

REF = REPO / "research" / "reference_policy"


def test_reference_files_are_unmodified_copies():
    for name in ("policy_reference.py", "test_policy.py"):
        assert hashlib.sha256((REF / name).read_bytes()).hexdigest() == hashlib.sha256((PACK / name).read_bytes()).hexdigest()


def test_original_reference_suite_passes_including_216_sequences():
    sys.path.insert(0, str(REF))
    try:
        test_policy = importlib.import_module("test_policy")
        counts = {"ok": 0, "fail": 0}

        class Result(unittest.TestResult):
            def addSubTest(self, test, subtest, outcome):
                super().addSubTest(test, subtest, outcome)
                counts["ok" if outcome is None else "fail"] += 1

        result = Result()
        unittest.defaultTestLoader.loadTestsFromModule(test_policy).run(result)
    finally:
        sys.path.remove(str(REF))
    assert result.testsRun == 6
    assert not result.failures and not result.errors
    assert counts == {"ok": 216, "fail": 0}
