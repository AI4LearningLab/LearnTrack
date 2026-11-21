import itertools,unittest
from policy_reference import State
EXPECTED={():('UNKNOWN','NONE',False),('P',):('DEVELOPING','LIMITED',False),('N',):('NEEDS_SUPPORT','LIMITED',False),('P','P'):('CONFIDENT','REPEATED',False),('N','N'):('NEEDS_SUPPORT','REPEATED',False),('P','N'):('DEVELOPING','LIMITED',True),('N','P'):('DEVELOPING','LIMITED',True)}
def ev(i,t,signal=None,eligible=True):
    return {'opportunity_id':str(i),'evidence_id':'E'+str(i),'eligible':eligible,'evidence_type':t,'misconception_events':[] if not signal else [{'misconception_id':'M_D10','signal':signal}]}
class PolicyTests(unittest.TestCase):
    def test_sequences(self):
        # Exhaustive all length-three sequences over six labels, 216 cases.
        for seq in itertools.product('PNWVZU',repeat=3):
            with self.subTest(seq=seq):
                s=State()
                for i,t in enumerate(seq):s.apply(ev(i,t))
                self.assertEqual(s.derive(),EXPECTED[tuple(t for t in seq if t in 'PN')[-2:]])
    def test_lifecycle(self):
        s=State()
        for i,(t,sig,status) in enumerate([('N','ENDORSE','CANDIDATE'),('N','ENDORSE','ACTIVE'),('P','CORRECT','ACTIVE'),('P','CORRECT','RESOLVED'),('N','ENDORSE','CANDIDATE')]):
            s.apply(ev(i,t,sig)); self.assertEqual(s.misconceptions['M_D10']['status'],status)
    def test_duplicate(self):
        s=State();s.apply(ev(1,'P'));self.assertFalse(s.apply(ev(1,'P')));self.assertEqual(s.derive(),EXPECTED[('P',)])
    def test_gate(self):
        s=State();self.assertFalse(s.apply(ev(1,'P',eligible=False)));self.assertEqual(s.derive(),EXPECTED[()])
    def test_no_phantom_misconception(self):
        s=State();s.apply(ev(1,'P','CORRECT'));self.assertEqual(s.misconceptions,{})
    def test_invalid_no_mutation(self):
        s=State()
        with self.assertRaises(ValueError):s.apply(ev(1,'P','ENDORSE'))
        self.assertEqual(s.derive(),EXPECTED[()]);self.assertEqual(s.seen,set())
if __name__=='__main__':unittest.main(verbosity=2)
