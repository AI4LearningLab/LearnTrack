"""Characterise reference-policy behaviour on cases the supplied tests do not cover. Observational only."""
import sys
sys.path.insert(0, sys.argv[1])
from policy_reference import State
def ev(i,t,sig=None,mid='M_D10',eligible=True,opp=None):
    return {'opportunity_id':opp if opp is not None else str(i),'evidence_id':'E'+str(i),'eligible':eligible,'evidence_type':t,
            'misconception_events':[] if not sig else [{'misconception_id':mid,'signal':sig}]}
def run(name, f):
    try: print(f"{name}: {f()}")
    except Exception as e: print(f"{name}: raised {type(e).__name__}: {e}")
def p1():
    s=State(); s.apply(ev(1,'P',opp='X')); r=s.apply(ev(2,'N',opp='X')); return f"second(N) accepted={r}, derive={s.derive()}  (contradiction in same opportunity silently first-wins, not U)"
def p2():
    s=State(); [s.apply(ev(i,'N','ENDORSE')) for i in (1,)]; s.apply(ev(2,'P','CORRECT')); s.apply(ev(3,'P','CORRECT')); return f"CANDIDATE->2 corrections -> {s.misconceptions['M_D10']['status']}"
def p3():
    s=State(); s.apply(ev(1,'N','ENDORSE')); s.apply(ev(2,'N','ENDORSE')); s.apply(ev(3,'P','CORRECT')); s.apply(ev(4,'N','ENDORSE')); m=s.misconceptions['M_D10']; return f"ACTIVE,corr,endorse -> {m}"
def p4():
    s=State(); return s.apply(ev(1,'P',opp=''))
def p5():
    s=State(); return s.apply({'opportunity_id':'1','evidence_id':'E1','eligible':True,'evidence_type':'X','misconception_events':[]})
def p6():
    s=State(); return s.apply({'opportunity_id':'1','evidence_id':'E1','eligible':True,'evidence_type':'N','misconception_events':[{'misconception_id':'M','signal':'ENDORSE'},{'misconception_id':'M','signal':'ENDORSE'}]})
def p7():
    s=State(); r=s.apply(ev(1,'N','ENDORSE',eligible=False)); return f"ineligible N+ENDORSE accepted={r}, misconceptions={s.misconceptions}"
def p8():
    s=State(); [s.apply(ev(i,t)) for i,t in enumerate('PPPPN')]; return f"PPPPN -> {s.derive()} (4 prior P forgotten; window=2)"
def p9():
    s=State(); [s.apply(ev(i,t)) for i,t in enumerate('NNNNP')]; return f"NNNNP -> {s.derive()}"
def p10():
    s=State(); s.apply(ev(1,'P','CORRECT',mid='M_D99')); return f"CORRECT for unseen misconception -> {s.misconceptions}"
def p11():
    s=State(); s.apply(ev(1,'N','ENDORSE')); s.apply(ev(2,'N','ENDORSE',mid='M_OTHER')); return f"different mids, independent streaks -> {s.misconceptions}"
for n,f in [('P1 same-opportunity P then N',p1),('P2 candidate resolves w/o activation',p2),('P3 active-correction-endorse',p3),
            ('P4 empty opportunity id',p4),('P5 unknown evidence type',p5),('P6 duplicate misconception ids',p6),
            ('P7 ineligible with signal',p7),('P8 long positive then one N',p8),('P9 long negative then one P',p9),
            ('P10 correction on unseen misconception',p10),('P11 two misconceptions',p11)]:
    run(n,f)
