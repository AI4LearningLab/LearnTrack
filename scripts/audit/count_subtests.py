"""Run test_policy and count every subtest outcome (unittest -v does not list passing subtests)."""
import sys, unittest
sys.path.insert(0, sys.argv[1])
import test_policy
class R(unittest.TextTestResult):
    sub_ok = 0; sub_fail = 0
    def addSubTest(self, test, subtest, outcome):
        super().addSubTest(test, subtest, outcome)
        if outcome is None: R.sub_ok += 1
        else: R.sub_fail += 1
suite = unittest.defaultTestLoader.loadTestsFromModule(test_policy)
res = unittest.TextTestRunner(resultclass=R, verbosity=1).run(suite)
print(f"tests_run={res.testsRun} failures={len(res.failures)} errors={len(res.errors)} subtests_passed={R.sub_ok} subtests_failed={R.sub_fail}")
