from pathlib import Path
import asyncio
from app.domain import AuthorizationRecord,ExecutionGrant,ExecutionAttempt,Investigation,CoverageItem,Observation,Assertion,VerificationRecord,DecisionRecord
from app.store import Store
from app.scope import Scope
from app.policy import Policy
from app.authorization import AuthorizationService


def test_v11_domain_tables_and_records_are_persisted(tmp_path):
    s=Store(str(tmp_path/'v11.db'))
    s.create_program(id='p1',name='Program 1')
    s.mission(id='m1',name='Run 1',goal='g',scope='target.example.com',config={},state='BOOT',program_id='p1')
    auth=AuthorizationRecord('p1','m1','execute','target.example.com','authorized','IN_SCOPE')
    s.save_authorization_record(auth)
    grant=ExecutionGrant(auth.id,'p1','m1','execute','target.example.com',scope_snapshot={'hosts':['target.example.com']},expires_at=9999999999)
    s.save_execution_grant(grant)
    attempt=ExecutionAttempt('p1','m1','terminal.exec','target.example.com',grant_id=grant.id)
    s.save_execution_attempt(attempt)
    s.save_investigation(Investigation('p1','m1','Can the target expose an unintended control?'))
    s.save_coverage_item(CoverageItem('p1','m1','HTTP discovery'))
    s.save_observation(Observation('p1','m1','Observed an HTTP service',source_ids=['ev-1']))
    s.save_assertion(Assertion('p1','m1','The service may expose an unintended control'))
    s.save_verification_record(VerificationRecord('p1','m1','assert-1',evidence_ids=['ev-1']))
    s.save_decision_record(DecisionRecord('p1','m1','pause','Operator review required'))
    assert len(s.authorization_records('m1'))==1
    assert len(s.execution_grants('m1'))==1
    assert len(s.execution_attempts('m1'))==1
    assert len(s.investigations('m1'))==1
    assert len(s.coverage_items('m1'))==1
    assert len(s.observations('m1'))==1
    assert len(s.assertions('m1'))==1
    assert len(s.verification_records('m1'))==1
    assert len(s.decision_records('m1'))==1


def test_authorization_service_requires_operator_instead_of_silent_denial(tmp_path):
    s=Store(str(tmp_path/'auth.db'))
    s.create_program(id='p1',name='Program 1')
    s.mission(id='m1',name='Run 1',goal='g',scope='allowed.example.com',config={},state='BOOT',program_id='p1')
    svc=AuthorizationService(s,Policy(Scope('allowed.example.com')))
    result=asyncio.run(svc.evaluate('m1','terminal.exec',{'command':'curl https://outside.example.com','_bountypilot_target':'outside.example.com'}))
    assert result['allowed'] is False
    assert result['status']=='requires_operator'
    assert result['decision_id']
    assert s.authorization_records('m1')[0]['status']=='requires_operator'


def test_authorization_service_issues_and_consumes_grant(tmp_path):
    s=Store(str(tmp_path/'grant.db'))
    s.create_program(id='p1',name='Program 1')
    s.mission(id='m1',name='Run 1',goal='g',scope='allowed.example.com',config={},state='BOOT',program_id='p1')
    svc=AuthorizationService(s,Policy(Scope('allowed.example.com')))
    result=asyncio.run(svc.evaluate('m1','network.http_get',{'url':'https://allowed.example.com'}))
    assert result['allowed'] is True
    attempt=svc.start_attempt('m1','network.http_get','allowed.example.com',grant_id=result['grant_id'])
    svc.finish_attempt(attempt,{'ok':True,'status':200})
    assert s.execution_attempts('m1')[0]['status']=='completed'
    assert s.execution_grants('m1')[0]['status']=='consumed'


def test_model_router_is_fixed_as_master_and_qwen_is_fixed_as_worker(monkeypatch, tmp_path):
    from app.model import ModelGateway
    from app.events import EventBus
    from app.store import Store
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.openai.azure.com/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test-key')
    monkeypatch.setenv('AZURE_DEPLOYMENT','model-router')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    gateway=ModelGateway(EventBus(Store(str(tmp_path/'providers.db'))))
    source=Path('app/model.py').read_text()
    assert "if role == 'master':" in source and "provider = 'router'" in source
    assert "elif role == 'worker':" in source and "provider = 'local'" in source
    assert gateway.provider_config('router')[1]=='model-router'
    assert gateway.provider_config('local')[1]=='qwen/qwen3-14b'
