"""Deterministic single-KC policy over validated, finalized opportunities.
This does NOT establish semantic correctness or validate raw LLM output.
One State per learner + domain + concept. Rebuild from authoritative events if
an already committed opportunity is corrected/retracted. Production persists
accepted opportunity keys, event order and state atomically.
"""
from dataclasses import dataclass, field

@dataclass
class State:
    recent_decisive: list = field(default_factory=list)
    seen: set = field(default_factory=set)
    misconceptions: dict = field(default_factory=dict)

    def apply(self, event):
        sign = event['evidence_type']
        if sign not in {'P','N','W','V','Z','U'}:
            raise ValueError('unknown evidence type')
        signals = event.get('misconception_events', [])
        expected = {'P':'CORRECT','N':'ENDORSE'}.get(sign)
        mids = [s['misconception_id'] for s in signals]
        if len(mids) != len(set(mids)) or any(s['signal'] != expected or expected is None for s in signals):
            raise ValueError('inconsistent misconception signal')
        if not event.get('eligible') or sign not in ('P','N'):
            return False
        key = event['opportunity_id']
        if not key:
            raise ValueError('opportunity required')
        if key in self.seen:
            return False
        self.seen.add(key)
        self.recent_decisive = (self.recent_decisive + [{'type':sign,'opportunity_id':key,'evidence_id':event['evidence_id']}])[-2:]
        for s in signals:
            mid = s['misconception_id']
            if s['signal']=='ENDORSE':
                m=self.misconceptions.setdefault(mid, {'status':'CANDIDATE','endorsement_streak':0,'correction_streak':0})
                if m['status']=='RESOLVED':
                    m.update(status='CANDIDATE',endorsement_streak=0,correction_streak=0)
                m['endorsement_streak']+=1; m['correction_streak']=0
                if m['endorsement_streak']>=2: m['status']='ACTIVE'
            elif mid in self.misconceptions:
                m=self.misconceptions[mid]
                if m['status'] in ('CANDIDATE','ACTIVE'):
                    m['endorsement_streak']=0; m['correction_streak']+=1
                    if m['correction_streak']>=2: m['status']='RESOLVED'
        return True

    def derive(self):
        v=[e['type'] for e in self.recent_decisive]
        if not v:return 'UNKNOWN','NONE',False
        if v==['P','P']:return 'CONFIDENT','REPEATED',False
        if v==['N','N']:return 'NEEDS_SUPPORT','REPEATED',False
        if v==['N']:return 'NEEDS_SUPPORT','LIMITED',False
        return 'DEVELOPING','LIMITED',len(v)==2 and v[0]!=v[1]
