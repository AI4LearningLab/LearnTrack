import asyncio
import uuid
from types import SimpleNamespace
import pytest
from app.main import app
from app.product import api
from fastapi.testclient import TestClient
from app.services.evidence_context import EvidenceExcerpt, enrich
from app.services.learner_snapshot import LearnerSnapshot, ConceptStateView, MisconceptionView
from app.services.strategy_selector import QueryAnalysis
from app.services.tutor_context import build_relevant_state
from app.providers.base import RawOutcome
from app.providers.exceptions import MalformedResponse, TruncatedOutput
from app.providers.types import LLMRequest, FinishReason
from app.experiments.config import ExperimentConfig, config_payload, prompts_for
from tests.support.mock_provider import MockProvider
from tests.test_evidence_validator import obs, ctx
from app.services.evidence_validator import validate_observations
from tests.test_rc2_scenarios import graph


def test_evidence_context_keeps_both_sides_of_conflict_excludes_irrelevant_and_unreferenced():
    snap=LearnerSnapshot('DSA',{'DSA:P04':ConceptStateView('DSA:P04','DEVELOPING','LIMITED',True,('p','n')),
                               'DSA:D07':ConceptStateView('DSA:D07','NEEDS_SUPPORT','LIMITED',False,('stack',))},
                          (MisconceptionView('DSA:M_P04','DSA:P04','CANDIDATE',('n',)),))
    rs=build_relevant_state(QueryAnalysis('PRACTICE_REQUEST',('DSA:P04',)),snap,graph())
    got=enrich(rs,snap,[EvidenceExcerpt('p','DSA:P04','P','4,2,0 reaches base'),EvidenceExcerpt('n','DSA:P04','N','recursion always stops'),EvidenceExcerpt('stack','DSA:D07','N','unrelated'),EvidenceExcerpt('old','DSA:P04','N','unreferenced')])
    assert '4,2,0 reaches base' in got.text and 'recursion always stops' in got.text
    assert 'unrelated' not in got.text and 'unreferenced' not in got.text
    assert got.trace['rendered_evidence_ids']==['n','p']


def test_conflicting_batch_retracts_existing_opportunity():
    msg='the midpoint works when the array is unsorted but actually it needs a sorted array'
    a=obs(source_quote='midpoint works when the array is unsorted')
    b=obs(evidence_type='P',correctness='CORRECT',source_quote='actually it needs a sorted array',misconception_events=[])
    ds=validate_observations([a,b],ctx(student_message=msg,finalized_decisive={'D10':'N'}))
    assert all(d.collapsed_to_u and d.conflicts_with_existing and not d.eligible for d in ds)


@pytest.mark.parametrize('text,finish,error',[('',FinishReason.STOP,MalformedResponse),('partial',FinishReason.MAX_TOKENS,TruncatedOutput)])
def test_bad_tutor_output_not_success(text,finish,error):
    p=MockProvider([RawOutcome(text,finish)])
    with pytest.raises(error): asyncio.run(p.generate_text(LLMRequest(model='mock',messages=[{'role':'user','content':'x'}])))


def test_diagnostic_endpoint_access_control(monkeypatch):
    monkeypatch.setattr(api,'secret',lambda:'a'*40)
    client=TestClient(app); path='/api/v1/research/experiments/'+str(uuid.uuid4())+'/diagnostics'
    assert client.get(path).status_code==401
    app.dependency_overrides[api.current_user]=lambda:SimpleNamespace(role='STUDENT',id=uuid.uuid4())
    try: assert client.get(path).status_code==403
    finally:app.dependency_overrides.clear()


def test_versioned_prompt_variant_and_heldout_block():
    base=dict(name='test',split='development',conditions=['B1','B3'])
    old=ExperimentConfig(**base);new=ExperimentConfig(**base,context_version='composer-evidence-v2')
    assert 'context_version' not in config_payload(old)
    assert 'common_tutor' in [p.prompt_id for p in prompts_for(old)]
    assert 'common_tutor_v2' in [p.prompt_id for p in prompts_for(new)]
    with pytest.raises(ValueError):ExperimentConfig(**{**base,'split':'evaluation'},context_version='composer-evidence-v2')
