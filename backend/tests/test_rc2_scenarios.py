"""All 74 supplied histories: scripted engineering fixtures, not live LLM or educational validation.
Never imports fixtures from production or sends design metadata to a real provider.
"""
import asyncio
import json
import sys
import importlib.util
from pathlib import Path
import pytest
from app.datasets.loader import load_pack
from app.datasets.extension import load_extension
from app.graph.memory import InMemoryGraphRepository
from app.services.evidence_analyzer import EvidenceAnalyzer, AnalyzerInput, AnalyzerSuccess, DialogueTurn
from app.services.evidence_pipeline import gate_context, select_dialogue, query_analysis_from
from app.services.evidence_validator import validate_observations
from app.services.mastery_policy import ConceptPolicyState
from app.services.learner_snapshot import LearnerSnapshot, ConceptStateView, MisconceptionView
from app.services.evidence_context import EvidenceExcerpt, enrich, MAX_EXCERPTS
from app.services.strategy_selector import select_strategy
from app.services.tutor_context import (PromptSet, TutorConfig, TranscriptTurn, build_relevant_state, build_b1, build_b2, build_b3, build_b4, build_b5, compose)
from app.services.prompt_registry import load_prompt
from app.providers.base import RawOutcome
from app.providers.types import FinishReason
from tests.support.mock_provider import MockProvider

ROOT=Path(__file__).resolve().parents[2]
PACK=load_pack(ROOT/'datasets/v1_original')
EXT=load_extension(ROOT/'datasets/v1_1_extension')
SCENARIOS=[s for pack in (PACK,EXT) for ss in pack.scenarios.values() for s in ss]
FIX=json.loads((Path(__file__).parent/'fixtures/scenario_intents.json').read_text(encoding='utf-8'))['scenarios']
spec=importlib.util.spec_from_file_location('rc2_reference_policy',ROOT/'research/reference_policy/policy_reference.py')
ref=importlib.util.module_from_spec(spec);sys.modules[spec.name]=ref;spec.loader.exec_module(ref)
CORR={'P':'CORRECT','N':'INCORRECT','W':'CORRECT','V':'INCORRECT','Z':'NOT_ASSESSED','U':'MIXED'}


def graph():
    g=InMemoryGraphRepository();g.import_domain(PACK.domain_pack,'test-only');return g


def snapshot(states, supports):
    return LearnerSnapshot('DSA',{f'DSA:{cid}':ConceptStateView(f'DSA:{cid}',*p.derive(),tuple(x['evidence_id'] for x in p.recent_decisive)) for cid,p in states.items()},
        tuple(MisconceptionView(f'DSA:{mid}',f'DSA:{cid}',v['status'],tuple(supports.get((cid,mid),[]))) for cid,p in states.items() for mid,v in p.misconceptions.items()))


def scripted(turn, f):
    sign=f['type']; mid=f.get('misconception'); cid=f['concept']
    if cid is None:
        return {'intent':'META_OR_NONEDUCATIONAL','target_concept_ids':[],'starts_new_task':False,'observations':[],'unclassified_misconceptions':[]}
    return {'intent':'ANSWERING_TASK','target_concept_ids':[cid], 'starts_new_task':True,
            'observations':[{'concept_id':cid,'correctness':CORR[sign],'evidence_type':sign,
            'assistance':f.get('assistance','NONE_OBSERVED'),'task_difficulty':'UNKNOWN','attribution':'STUDENT_OWN',
            'source_quote':turn.content,'reason':'Test fixture only.',
            'misconception_events':[{'misconception_id':mid,'signal':'CORRECT' if sign=='P' else 'ENDORSE'}] if mid and sign in ('P','N') else []}], 'unclassified_misconceptions':[]}


async def exercise(sc):
    g=graph(); fs=FIX[sc.id]; students=[t for t in sc.history if t.role=='student']; assert set(fs)=={t.id for t in students}
    scripts=[scripted(t,fs[t.id]) for t in students]
    # Target for final query comes from a scripted fixture ONLY. Do not confuse this with a measured analyzer result.
    scripts.append({'intent':'PRACTICE_REQUEST','target_concept_ids':[sc.target_concept],'starts_new_task':False,'observations':[],'unclassified_misconceptions':[]})
    mock=MockProvider([RawOutcome(json.dumps(v),FinishReason.STOP) for v in scripts],max_retries=0)
    analyzer=EvidenceAnalyzer(mock,'fixture',g,temperature=0)
    seen=[];last=None; states={}; refs={}; supports={}; quotes=[]; accepted=blocked=0
    for turn in sc.history:
        if turn.role=='assistant':
            seen.append(DialogueTurn(turn.role,turn.content));last=turn.content;continue
        snap=snapshot(states,supports)
        result=await analyzer.analyze(AnalyzerInput('DSA',turn.content,select_dialogue(seen),None,None,[]))
        assert isinstance(result,AnalyzerSuccess)
        if not result.output.observations:
            assert fs[turn.id]['concept'] is None
            blocked+=1;seen.append(DialogueTurn(turn.role,turn.content));continue
        [d]=validate_observations(result.output.observations,gate_context(g,'DSA',turn.content,last,turn.opportunity_id))
        assert d.accepted,(sc.id,turn.id,d.reasons)
        cid=d.observation.concept_id;sign=d.observation.evidence_type.value
        event={'evidence_type':sign,'eligible':d.eligible,'opportunity_id':turn.opportunity_id,'evidence_id':turn.id,
               'misconception_events':[x.model_dump(mode='json') for x in d.observation.misconception_events]}
        p=states.setdefault(cid,ConceptPolicyState());r=refs.setdefault(cid,ref.State())
        before=p.derive(); counted=p.apply(event); assert counted==r.apply(event)
        assert p.derive()==r.derive() and p.recent_decisive==r.recent_decisive and p.misconceptions==r.misconceptions
        if counted:
            accepted+=1;quotes.append(EvidenceExcerpt(turn.id,'DSA:'+cid,sign,turn.content,'Test fixture only.',len(quotes)))
            for mid,_,_ in p.last_transitions:supports.setdefault((cid,mid),[]).append(turn.id)
        else:
            blocked+=1;assert p.derive()==before
        seen.append(DialogueTurn(turn.role,turn.content))
    snap=snapshot(states,supports);before=snap.fingerprint()
    final=await analyzer.analyze(AnalyzerInput('DSA',sc.final.content,select_dialogue(seen),None,None,[]))
    assert isinstance(final,AnalyzerSuccess)
    q=query_analysis_from(final,g,'DSA'); state=build_relevant_state(q,snap,g); improved=enrich(state,snap,quotes)
    assert snap.fingerprint()==before
    assert len(improved.trace['rendered_evidence_ids'])<=MAX_EXCERPTS
    assert set(improved.trace['rendered_evidence_ids'])<={x.id for x in quotes}
    assert all(x.concept_id in improved.trace['included_concepts'] for x in quotes if x.id in improved.trace['rendered_evidence_ids'])
    # All B prompts have identical common system prompt except B5's intentionally added strategy.
    ps=PromptSet(load_prompt('common_tutor_v2'),PromptSet.load().strategies)
    tc=TutorConfig('mock','fixture',2048,.3)
    ctxs=[build_b1(),build_b2([TranscriptTurn(t.role,t.content,t.session) for t in sc.history]),build_b3(improved),build_b4('Test-only ordinary summary.'),build_b5(improved,select_strategy(q,snap,improved.prereqs))]
    composed=[compose(sc.final.content,sc.assessment_mode,c,tc,ps) for c in ctxs]
    assert all(x.request.system==composed[0].request.system for x in composed[:4])
    assert all(sc.final.content in x.record['user'] for x in composed)
    assert 'EARLIER CONVERSATION' not in composed[0].record['user'] and 'LEARNER INFORMATION' not in composed[0].record['user']
    assert 'LEARNER INFORMATION' not in composed[1].record['user']
    assert 'EARLIER CONVERSATION' not in composed[2].record['user'] and ctxs[2].strategy is None
    assert 'LEARNER INFORMATION' not in composed[3].record['user'] and ctxs[4].strategy is not None
    assert len(mock.calls)==len(students)+1
    return {'scenario':sc.id,'split':sc.split,'turns':len(students),'decisive_counted':accepted,'record_only_or_duplicate':blocked,
            'final_states':{cid:p.snapshot() for cid,p in states.items()},'selected_evidence':improved.trace['rendered_evidence_ids'],
            'strategy':ctxs[4].strategy.strategy,'status':'PASS (scripted policy/prompt regression)'}


@pytest.mark.parametrize('sc',SCENARIOS,ids=[s.id for s in SCENARIOS])
def test_all_scenario_replay_contracts(sc):
    asyncio.run(exercise(sc))


def test_d01_fixture_expected_lifecycle():
    result=asyncio.run(exercise(next(s for s in SCENARIOS if s.id=='D01')))
    p=result['final_states']['P04']
    assert p['mastery']=='DEVELOPING' and p['conflict']
    assert p['misconceptions']['M_P04']['status']=='CANDIDATE'
    assert set(result['selected_evidence'])=={'D01-U4','D01-U5'}
    assert result['strategy']=='DIAGNOSTIC_QUESTION'
