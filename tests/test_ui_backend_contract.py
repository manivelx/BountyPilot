from pathlib import Path
import os

def test_tool_preview_is_lazy():
    from app.tools import ToolGateway
    class P: pass
    class B: pass
    class S: pass
    g=ToolGateway(P(),B(),S())
    assert 'printf' in g.preview('terminal.exec',{'command':'printf ok'})
    assert 'url' not in g.preview('terminal.exec',{'command':'printf ok'})

def test_unified_system_health_contract():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    r=TestClient(main.app).get('/api/system/health')
    assert r.status_code==200
    body=r.json()
    assert {'models','integrations','version'} <= set(body)
    assert 'inference_verified' in body['models']['router']
    assert 'inference_verified' in body['models']['local']

def test_tool_health_and_integration_contract(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    assert c.get('/api/system/tools').status_code==200
    assert c.get('/api/system/integrations').status_code==200

def test_program_runs_keep_execution_events_isolated(tmp_path):
    from app.store import Store
    s=Store(str(tmp_path/'isolation.sqlite'))
    s.create_program(id='p1',name='Program One')
    s.create_program(id='p2',name='Program Two')
    s.mission(id='r1',name='Run One',goal='g',config={},state='BOOT',program_id='p1')
    s.mission(id='r2',name='Run Two',goal='g',config={},state='BOOT',program_id='p2')
    s.event('r1','user.message',{'message':'one'})
    s.event('r2','user.message',{'message':'two'})
    assert [row['type'] for row in s.events('r1')] == ['user.message']
    assert [row['type'] for row in s.events('r2')] == ['user.message']
    assert s.program_runs('p1')[0]['id']=='r1'
    assert s.program_runs('p2')[0]['id']=='r2'

def test_create_respects_autopilot_flag(tmp_path,monkeypatch):
    monkeypatch.setenv('DB_PATH',str(tmp_path/'autopilot.sqlite'))
    from fastapi.testclient import TestClient
    import importlib, app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Manual','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    assert r.status_code==200
    m=c.get('/api/missions/'+r.json()['id']).json()
    assert m['config']['autopilot'] is False


def test_local_model_test_endpoint_exists():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    assert c.post('/api/models/test-local').status_code in {200,400,500}


def test_report_endpoint_contract(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'reports.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Report Contract','goal':'Authorized localhost test','network_scope':'127.0.0.1','autopilot':False})
    assert r.status_code==200
    mid=r.json()['id']
    checks={
        'report':('text/markdown',),
        'report/download':('text/markdown',),
        'report/html':('text/html',),
        'report/json':('application/json',),
        'report/files':('application/json',),
    }
    for suffix,types in checks.items():
        x=c.get(f'/api/missions/{mid}/{suffix}')
        assert x.status_code==200, (suffix,x.text)
        assert x.headers['content-type'].split(';')[0] in types
    links=c.get(f'/api/missions/{mid}/report/files').json()
    assert links['markdown'].endswith('/report')
    assert links['markdown_download'].endswith('/report/download')
    assert links['html'].endswith('/report/html')


def test_history_contains_only_persistent_missions(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'History Mission','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    assert r.status_code==200
    items=c.get('/api/projects').json()
    assert any(x['name']=='History Mission' and x['run_count']>=1 and 'active_run_id' in x for x in items)

def test_history_has_no_legacy_history_routes():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    assert c.get('/api/history/securedrop').status_code==404

def test_database_health_contract():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.get('/api/system/database')
    assert r.status_code==200
    body=r.json()
    assert body['integrity_check']=='ok'
    assert body['journal_mode'].lower()=='wal'
    assert 'missions' in body['counts']

def test_model_health_does_not_mark_router_ready_from_configuration(monkeypatch):
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.invalid/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test')
    monkeypatch.setenv('AZURE_DEPLOYMENT','model-router')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    h=asyncio.run(ModelGateway(B()).health())
    assert h['router']['configured'] is True
    assert h['router']['inference_verified'] is False
    assert h['router']['probe'].get('inference_verified',False) is False


def test_local_health_requires_model_presence(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    h=asyncio.run(ModelGateway(B()).health())
    assert h['local']['probe']['model_present'] is False




def test_local_health_exposes_instance_state(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    async def fake_loaded(force=False):
        return {'ok':True,'model_key':'qwen/qwen3-14b','instance_id':'qwen/qwen3-14b','loaded_instances':[{'id':'qwen/qwen3-14b','config':{'parallel':1}}]}
    g._local_loaded_instance=fake_loaded
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,**kwargs):
            return type('G',(),{'status_code':200,'headers':{'content-type':'application/json'},'json':lambda self:{'data':[]}})()
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    h=asyncio.run(g.health())
    assert h['local']['loaded_instance_count']==1
    assert h['local']['instance_id']=='qwen/qwen3-14b'
    assert h['local']['instance_config']['parallel']==1


def test_local_worker_reuses_single_loaded_lmstudio_instance(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    monkeypatch.setenv('LOCAL_MODEL','qwen3-14b')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    captured={}
    class R:
        status_code=200
        headers={'content-type':'application/json'}
        is_success=True
        def json(self): return {'choices':[{'message':{'content':'OK'}}],'model':'qwen/qwen3-14b-instance'}
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,**kwargs):
            return type('G',(),{'status_code':200,'headers':{'content-type':'application/json'},'is_success':True,'json':lambda self:{'models':[{'key':'qwen/qwen3-14b','loaded_instances':[{'id':'qwen/qwen3-14b','config':{'parallel':1,'context_length':8192}}]}]}})()
        async def post(self,url,**kwargs): captured.update(kwargs); return R()
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    out=asyncio.run(g.test_local())
    assert out['ok'] is True
    assert captured['json']['model']=='qwen/qwen3-14b'
    assert out['loaded_instances'][0]['config']['parallel']==1


def test_local_test_reports_empty_success_response(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    monkeypatch.setenv('LOCAL_MODEL','qwen3-14b')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,**kwargs):
            return type('G',(),{'status_code':200,'headers':{'content-type':'application/json'},'is_success':True,'json':lambda self:{'models':[{'key':'qwen/qwen3-14b','loaded_instances':[{'id':'qwen/qwen3-14b','config':{'parallel':1}}]}]}})()
        async def post(self,*a,**kwargs):
            return type('R',(),{'status_code':200,'headers':{'content-type':'application/json'},'is_success':True,'reason_phrase':'OK','json':lambda self:{'choices':[{'message':{}}]}})()
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    out=asyncio.run(g.test_local())
    assert out['ok'] is False
    assert out['error']=='LOCAL_INFERENCE_EMPTY_RESPONSE'
    assert 'non-empty assistant completion' in out['expected']


def test_local_worker_blocks_multiple_loaded_instances(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    monkeypatch.setenv('LOCAL_MODEL','qwen3-14b')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    calls=[]
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,**kwargs):
            return type('G',(),{'status_code':200,'headers':{'content-type':'application/json'},'is_success':True,'json':lambda self:{'models':[{'key':'qwen/qwen3-14b','loaded_instances':[{'id':'qwen/qwen3-14b-a','config':{'parallel':1}},{'id':'qwen/qwen3-14b-b','config':{'parallel':4}}]}]}})()
        async def post(self,*a,**kwargs): calls.append(kwargs); raise AssertionError('inference must not start with multiple instances')
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    out=asyncio.run(g.test_local())
    assert out['ok'] is False
    assert out['error']=='MULTIPLE_LOCAL_MODEL_INSTANCES'
    assert len(out['loaded_instances'])==2
    assert not calls


def test_local_completion_uses_loaded_instance_id(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    monkeypatch.setenv('LOCAL_MODEL','qwen3-14b')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    captured={}
    class R:
        status_code=200
        headers={'content-type':'application/json'}
        def json(self): return {'choices':[{'message':{'content':'{}'}}]}
        def raise_for_status(self): pass
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,**kwargs):
            return type('G',(),{'status_code':200,'headers':{'content-type':'application/json'},'is_success':True,'json':lambda self:{'models':[{'key':'qwen/qwen3-14b','loaded_instances':[{'id':'qwen/qwen3-14b','config':{'parallel':1}}]}]}})()
        async def post(self,url,**kwargs): captured.update(kwargs); return R()
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    out=asyncio.run(g.complete('m',[{'role':'user','content':'test'}],role='worker',force_provider='local'))
    assert out=='{}'
    assert captured['json']['model']=='qwen/qwen3-14b'

def test_model_router_prefers_canonical_azure_endpoint(monkeypatch):
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.openai.azure.com/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test')
    monkeypatch.setenv('AZURE_DEPLOYMENT','model-router')
    monkeypatch.setenv('MODEL_ROUTER_URL','https://example.services.ai.azure.com/api/projects/demo')
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    assert g.router_endpoint() == 'https://example.openai.azure.com/openai/v1/chat/completions'
    assert g.provider_config('router')[2].get('api-key') == 'test'


def test_worker_does_not_fallback_to_master(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1/v1/chat/completions')
    monkeypatch.setenv('AZURE_ENDPOINT','')
    monkeypatch.setenv('MODEL_ROUTER_URL','')
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    assert g.provider_config('local')[0].startswith('http://127.0.0.1:1')
    assert g.router_endpoint()==''
    assert g.last_provider.get('worker') is None


def test_mission_chat_accepts_operator_continue(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'chat.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Chat','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    mid=r.json()['id']
    x=c.post(f'/api/missions/{mid}/chat',json={'message':'continue'})
    assert x.status_code==200 and x.json()['ok'] is True
    assert any(e['type']=='user.message' and e['data'].get('message')=='continue' for e in c.get(f'/api/missions/{mid}').json()['events'])

def test_local_test_disables_thinking_to_avoid_wasted_tokens(monkeypatch):
    # The verify call only needs to prove a loaded Qwen3 instance can produce a
    # visible completion. Without disabling the model's hidden reasoning, a
    # verify call can silently burn its entire token budget on a <think> block
    # and come back empty (this is why verify_max_tokens exists at all) -
    # every connectivity check should ask the server to skip that reasoning
    # pass instead of just hoping the budget is big enough.
    monkeypatch.setenv('LOCAL_MODELS_ENABLED', 'true')
    monkeypatch.setenv('LOCAL_MODEL_URL', 'http://127.0.0.1:1/v1/chat/completions')
    monkeypatch.setenv('LOCAL_MODEL', 'qwen/qwen3-14b')
    from app.model import ModelGateway
    class B:
        async def emit(self, *a, **k): pass
    g = ModelGateway(B())
    captured = {}
    class R:
        status_code = 200
        headers = {'content-type': 'application/json'}
        def json(self): return {'model': 'qwen3-14b', 'choices': [{'message': {'content': 'OK'}}], 'usage': {'completion_tokens': 4}}
        @property
        def is_success(self): return True
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, **kwargs): captured.update(kwargs); return R()
    import asyncio, app.model as model
    async def _ready(force=False):
        return {'ok': True, 'instance_id': 'qwen3-14b:0', 'loaded_instances': ['qwen3-14b:0']}
    monkeypatch.setattr(g, '_local_loaded_instance', _ready)
    monkeypatch.setattr(model.httpx, 'AsyncClient', lambda **kwargs: C())
    out = asyncio.run(g.test_local())
    assert out['ok'] is True
    assert captured['json']['chat_template_kwargs'] == {'enable_thinking': False}
    # chat_template_kwargs alone is a vLLM/SGLang-style extension that LM
    # Studio's llama.cpp backend silently ignores; /no_think is parsed by
    # Qwen3's own chat template and works regardless of which server is
    # hosting the model, so it must be present as a fallback either way.
    assert '/no_think' in captured['json']['messages'][0]['content']

def test_hexstrike_cwd_derives_from_custom_command(monkeypatch, tmp_path):
    # A custom HEXSTRIKE_MCP_COMMAND pointing anywhere other than the default
    # Kali path previously still launched with a hardcoded cwd, so the bridge
    # failed with an opaque FileNotFoundError even when the command itself was
    # exactly right. The working directory must follow the configured script.
    monkeypatch.delenv('HEXSTRIKE_MCP_CWD', raising=False)
    monkeypatch.setenv('HEXSTRIKE_MCP_COMMAND', f'/usr/bin/python3 {tmp_path}/bridge.py --server http://127.0.0.1:8888')
    from app.integrations import IntegrationRegistry
    reg = IntegrationRegistry()
    assert reg._clients['hexstrike_mcp'].cwd == str(tmp_path)

def test_router_test_uses_reasoning_budget(monkeypatch):
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.openai.azure.com/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test')
    monkeypatch.setenv('AZURE_DEPLOYMENT','model-router')
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    captured={}
    class R:
        status_code=200
        headers={'content-type':'application/json'}
        def json(self): return {'choices':[{'message':{'content':'BountyPilot router test OK'}}]}
        @property
        def is_success(self): return True
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,url,**kwargs): captured.update(kwargs); return R()
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    import asyncio
    out=asyncio.run(g.test_router())
    assert out['ok'] is True
    assert 'max_tokens' not in captured['json']
    assert captured['json']['reasoning_effort']=='low'


def test_mission_response_exposes_persistent_cycle(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'cycle.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Cycle','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    mid=r.json()['id']
    main.store.setkv(mid,'cycle',7)
    assert c.get('/api/missions/'+mid).json()['cycle']==7

def test_model_usage_endpoint_contract(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'usage.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.get('/api/models/usage')
    assert r.status_code==200
    body=r.json()
    assert {'totals','daily','cycles','router'} <= set(body)
    assert body['totals']['total_tokens']==0

def test_system_overview_contract():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.get('/api/system/overview')
    assert r.status_code==200
    body=r.json()
    assert {'models','integrations','tools','database','usage','version'} <= set(body)
    assert body['version']=='12.0.2'

def test_program_create_persists_program_and_run(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'program.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/programs',json={'name':'SecureDrop','platform':'Generic','program_details':'In Scope\nexample.com\nOut of Scope\nadmin.example.com','autopilot':False})
    assert r.status_code==200
    body=r.json(); assert body['program_id'] and body['run_id']
    p=c.get('/api/programs/'+body['program_id']).json()
    assert p['program']['name']=='SecureDrop'
    assert p['program']['active_run_id']==body['run_id']
    assert p['runs'][0]['program_id']==body['program_id']


def test_master_context_contains_original_briefing_and_stored_program_state(tmp_path):
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.orchestrator import MasterOrchestrator
    s=Store(str(tmp_path/'ctx.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    pid='prog-ctx'; s.create_program(id=pid,name='SecureDrop',goal='test',platform='Generic',briefing='Original briefing with special rule XYZ',config={'program_details':'Original briefing with special rule XYZ'},state='ACTIVE')
    s.mission(id='runctx',name='SecureDrop',goal='test',scope='example.com',config={'program_details':'Original briefing with special rule XYZ','network_scope':'example.com'},state='BOOT',program_id=pid)
    orch=MasterOrchestrator(s,b,p,ToolGateway(p,b,s),None)
    ctx=orch.compact_context('runctx',1)
    assert ctx['briefing']=='Original briefing with special rule XYZ'
    assert ctx['program']['name']=='SecureDrop'
    assert 'previous_runs' in ctx['program']
    assert 'does not access the SQLite file directly' in ctx['stored_program_context']


def test_frontend_event_render_does_not_poll_program_list():
    js=Path('web/app.js').read_text()
    assert "render();refreshProgramList()" not in js
    assert "setInterval(()=>refreshSystemIndicators(false)" not in js
    assert "indicatorBusy" in js


def test_router_normal_completion_omits_temperature_by_default(monkeypatch):
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.openai.azure.com/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test')
    monkeypatch.setenv('AZURE_DEPLOYMENT','model-router')
    monkeypatch.delenv('MASTER_REASONING_EFFORT', raising=False)
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    captured={}
    class R:
        status_code=200
        headers={'content-type':'application/json'}
        def json(self): return {'choices':[{'message':{'content':'{}'}}]}
        def raise_for_status(self): pass
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,url,**kwargs): captured.update(kwargs); return R()
    import app.model as model, asyncio
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    asyncio.run(g.complete('m',[{'role':'user','content':'test'}],role='master',force_provider='router'))
    assert 'temperature' not in captured['json']
    assert 'reasoning_effort' not in captured['json']


def test_run_endpoint_does_not_spawn_duplicate_active_run(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'run.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Run','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    mid=r.json()['id']; eng=main.get_engine(mid); eng.running.add(mid)
    x=c.post(f'/api/missions/{mid}/run')
    assert x.status_code==200 and x.json()['started'] is False and x.json()['running'] is True
    eng.running.discard(mid)


def test_frontend_watchfloor_and_execution_surfaces_are_present():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text(); html=Path('web/index.html').read_text()
    assert 'renderExecution' in js and 'Current Work Package' in js
    assert 'tool.start' in js and 'tool.finish' in js
    assert 'terminal-command-input' in js and '/api/missions/' in js and '/terminal' in js
    assert 'class="system-loading"' in js and 'class="spinner"' in js
    assert 'execution-status' in html and 'stream-status' in html
    assert '.execution-log' in css

def test_frontend_new_program_is_briefing_first():
    from pathlib import Path
    html=Path("web/index.html").read_text()
    assert 'id="program_details"' in html
    assert 'architecture-strip' not in html
    assert 'chat-preview' not in html


def test_manual_stop_is_resumable():
    src=Path("app/engine.py").read_text()
    assert "State.WAITING_FOR_OPERATOR" in src
    assert "request_stop" in src
    assert "_acknowledge_stop" in src


def test_model_health_cache_invalidates_after_verification():
    src=Path("app/model.py").read_text()
    assert "self._health_cache=None; self._health_cache_ts=0.0" in src


def test_legacy_cancelled_runs_have_an_explicit_recovery_path():
    js=Path('web/app.js').read_text(); src=Path('app/__main__.py').read_text()
    assert 'legacyResumable=!!data.legacy_resumable' in js
    assert 'restore_legacy_cancelled' in src


def test_chat_does_not_turn_operator_messages_into_implicit_resume():
    src=Path('app/__main__.py').read_text()
    assert "m['state'] not in {'FAILED','CANCELLED','WAITING_FOR_OPERATOR'}" in src
    assert "not store.getkv(mid,'stop_requested',False)" in src


def test_version_is_injected_into_ui_from_backend():
    src=Path('app/__main__.py').read_text(); html=Path('web/index.html').read_text()
    assert "replace('__BP_VERSION__',__version__)" in src
    assert '__BP_VERSION__' in html


def test_sidebar_and_models_tools_use_current_component_system():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'programs.map' in js
    assert 'platform-grid' in js and 'models-grid' in js and 'tools-grid' in js
    assert '.system-card{' in css
    assert '.program-list{max-height:240px;overflow:auto' in css


def test_live_stream_is_subscribed_and_replayed_from_durable_history():
    src=Path('app/__main__.py').read_text()
    assert 'bus.subscribe(mid)' in src
    assert 'event_window' in src
    assert 'stream.heartbeat' in src


def test_event_history_is_bounded_and_incremental():
    js=Path('web/app.js').read_text(); src=Path('app/__main__.py').read_text()
    assert 'EVENT_LIMIT' in js and 'syncLiveEvents' in js
    assert "limit=max(1,min(int(event_limit),5000))" in src
    assert "@app.get('/api/missions/{mid}/events')" in src


def test_version_bump_is_complete():
    import app
    version=app.__version__
    assert version=='12.0.2'
    assert version in Path('run_kali.sh').read_text()
    assert f'v{version}' in Path('web/style.css').read_text()
    assert f'app.js?v={version}' in Path('web/index.html').read_text()
    assert version in Path('README.md').read_text()


def test_model_usage_and_request_trace_are_visible():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'Token usage' in js and 'renderTokenUsageGraph' in js
    assert '/model-requests?limit=120' in js
    assert 'renderModelRequestTrace' in js
    assert '.request-card' in css


def test_live_execution_events_render_command_and_output():
    js=Path('web/app.js').read_text()
    for marker in ['model.start','tool.start','tool.output','tool.finish','live-output']:
        assert marker in js
    assert 'startUsageLive' not in js

def test_models_tools_refresh_is_manual_and_not_periodic():
    js=Path('web/app.js').read_text()
    assert 'usageRefreshTimer' not in js and 'startUsageLive' not in js
    assert 'setInterval(()=>refreshSystemIndicators(false)' not in js
    assert 'refreshSystemIndicators(true)' in js

def test_program_briefing_and_memory_activity_are_visible():
    js=Path('web/app.js').read_text()
    assert 'Program briefing stored' in js
    assert 'eventCard(event)' in js and 'events.filter' in js

def test_stream_and_execution_states_are_distinct():
    js=Path('web/app.js').read_text(); html=Path('web/index.html').read_text()
    assert 'execution-status' in html and 'stream-status' in html
    assert 'STREAM · CONNECTED' in js
    assert 'catchUpAfterAction' in js


def test_provider_verification_uses_status_badges():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'inference_verified' in js
    assert '.status-badge' in css

def test_light_dark_theme_and_watchfloor_components_exist():
    css=Path('web/style.css').read_text(); js=Path('web/app.js').read_text()
    # v12.0 Red & White redesign: light theme's bg token changed with the
    # palette; what this test actually guards is that both themes are real,
    # distinct, populated blocks, not one specific legacy hex.
    assert '--bg:#f6f5f6' in css and 'theme-light' in css and 'theme-dark' in css
    assert 'Current Work Package' in js

def test_pipeline_visibility_contract_is_event_driven():
    js=Path('web/app.js').read_text()
    for token in ['tool.start','tool.output','tool.finish','model.cancelled']:
        assert token in js


def test_frontend_uses_real_model_assets_and_single_briefing_intake():
    from pathlib import Path
    js=Path('web/app.js').read_text(); html=Path('web/index.html').read_text()
    assert 'MODEL' in js and 'INTEGRATION' in js
    assert 'QWEN' in js or 'local' in js
    assert 'Optional program metadata' not in html
    assert 'id="program_details"' in html


def test_evidence_and_scope_surfaces_are_present():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'Raw artifacts are authoritative' in js
    assert 'Authorization & scope' in js
    assert '.evidence-card' in css and '.scope-card' in css


def test_execution_uses_bountypilot_logo_for_system_events():
    assert '/static/bountypilot-mark.png' in Path('web/app.js').read_text()


def test_report_open_endpoints_are_distinct_from_download(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'reports-open.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'program_details':'In scope:\n127.0.0.1','autopilot':False})
    mid=r.json()['id']
    links=c.get(f'/api/missions/{mid}/report/files').json()
    assert links['markdown'] != links['markdown_download']

def test_tool_health_exposes_install_state():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    body=c.get('/api/system/tools').json()
    assert body['tools'] and all('available' in x and 'status' in x for x in body['tools'])

def test_single_briefing_can_derive_program_name(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'program-name.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/programs',json={'program_details':'SecureDrop Security Program\n\nIn scope:\nexample.com','autopilot':False})
    assert r.status_code==200
    p=c.get('/api/programs').json()[0]
    assert p['name']=='SecureDrop Security Program'

def test_frontend_uses_real_model_assets_and_single_briefing_intake():
    from pathlib import Path
    js=Path('web/app.js').read_text()
    html=Path('web/index.html').read_text()
    assert 'MODEL' in js and 'INTEGRATION' in js
    assert 'QWEN' in js or 'local' in js
    assert 'Optional program metadata' not in html
    assert 'id="program_details"' in html


def test_v1015_state_language_and_completed_animation_contract():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'WAITING_FOR_OPERATOR' in js
    assert 'execution' in js
    assert '.timeline-card' in css

def test_v1015_evidence_and_scope_surfaces():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'Raw artifacts are authoritative' in js
    assert 'Authorization & scope' in js
    assert '.evidence-card' in css and '.scope-card' in css

def test_v1015_execution_uses_bountypilot_logo_for_system_events():
    js=Path('web/app.js').read_text()
    assert '/static/bountypilot-mark.png' in js

def test_v1015_dynamic_external_tools_are_real_catalog_entries():
    from app.tools import ToolGateway
    class P:
        def check(self,*a): return True,'ok'
        async def pace(self): pass
    class B:
        async def emit(self,*a,**k): pass
    class S: pass
    class I:
        def tool_catalog(self): return [{'tool':'burp.send_request','kind':'mcp','available':True,'status':'READY'}]
    g=ToolGateway(P(),B(),S(),I())
    assert any(x['tool']=='burp.send_request' for x in g.catalog())

def test_v1015_master_can_accept_discovered_burp_tool(tmp_path):
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.orchestrator import MasterOrchestrator
    class Model:
        async def complete(self,*a,**k): return '{"continue_assessment":true,"cycle_goal":"test","tasks":[{"kind":"burp","title":"Inspect authorized site","target":"https://example.com","allowed_tools":["burp.send_request"],"args":{},"worker_instructions":"inspect","verification":"record","priority":1}]}'
    class I:
        def tool_catalog(self): return [{'tool':'burp.send_request'}]
    s=Store(str(tmp_path/'mcp.sqlite')); b=EventBus(s); sc=Scope('https://example.com'); pol=Policy(sc,{})
    o=MasterOrchestrator(s,b,pol,ToolGateway(pol,b,s,I()),Model())
    pid='prog';s.create_program(id=pid,name='P',config={'program_details':'brief'},state='ACTIVE')
    s.mission(id='m',name='P',goal='test',scope='https://example.com',config={'program_details':'brief','network_scope':'https://example.com'},state='BOOT',program_id=pid)
    import asyncio
    d=asyncio.run(o.decide('m',1))
    assert d.tasks and d.tasks[0]['preferred_tools']==['burp.send_request']

def test_v1015_raw_evidence_analysis_includes_worker_advisories(tmp_path):
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.engine import Engine
    from app.models import Evidence
    class Model:
        def __init__(self): self.prompt=''
        async def complete(self,mid,msgs,**kwargs): self.prompt=msgs[-1]['content']; return '[]'
    s=Store(str(tmp_path/'ev.sqlite')); b=EventBus(s); sc=Scope('example.com'); pol=Policy(sc,{})
    model=Model(); e=Engine(s,b,pol,ToolGateway(pol,b,s),model)
    s.mission(id='m',name='P',goal='test',scope='example.com',config={'program_details':'brief'},state='BOOT')
    ev=Evidence('tool-result','example.com','RAW-SECRET-123','hash',{}) ; s.save_evidence('m',ev)
    s.setkv('m','worker_advisories',[{'cycle':1,'text':'Inspect reflected parameters next.'}])
    import asyncio
    asyncio.run(e.analyze('m',{},1))
    assert 'RAW-SECRET-123' in model.prompt
    assert 'Inspect reflected parameters next.' in model.prompt

def test_authorization_decision_ledger_is_persistent_and_operator_resolvable(tmp_path):
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Auth Ledger','goal':'Authorized test','program_details':'In Scope\nexample.com','network_scope':'example.com','autopilot':False})
    assert r.status_code==200
    mid=r.json()['id']
    main.store.setkv(mid,'authorization_decisions',[{'decision_id':'auth-test','proposal_id':'wp-test','cycle':1,'kind':'host','title':'Test outside target','target':'evil.example.net','status':'rejected','reason':'HOST_OUT_OF_SCOPE','authorization_authority':'bountypilot','enforced':True}])
    x=c.get('/api/missions/'+mid).json()
    assert x['authorization_decisions'][0]['decision_id']=='auth-test'
    assert x['authorization_decisions'][0]['status']=='rejected'
    y=c.post('/api/missions/'+mid+'/authorization/resolve',json={'decision_id':'auth-test','action':'reject'})
    assert y.status_code==200 and y.json()['ok'] is True
    z=c.get('/api/missions/'+mid).json()
    assert z['authorization_decisions'][0]['status']=='operator_rejected'


def test_model_router_session_affinity_payload_and_metadata(monkeypatch):
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.openai.azure.com/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test')
    monkeypatch.setenv('AZURE_DEPLOYMENT','model-router')
    monkeypatch.setenv('MODEL_ROUTER_SESSION_AFFINITY','true')
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    captured={}
    class R:
        status_code=200
        headers={'content-type':'application/json','x-ms-request-id':'azure-req-123'}
        def json(self):
            return {'id':'chat-1','model':'gpt-5-mini','choices':[{'message':{'content':'{}'},'finish_reason':'stop'}], 'usage':{'prompt_tokens':10,'completion_tokens':4,'total_tokens':14,'prompt_tokens_details':{'cached_tokens':6}}, 'model_selection_details':{'model_router_details':{'mode':'balanced','session_affinity':{'mode':'sticky','source':'session_id_payload','decision':'retain'},'routing_trace':[{'latency_ms':8,'attempts':[{'model':'gpt-5-mini','result':{'status':200}}]}]}}}
        def raise_for_status(self): pass
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,url,**kwargs): captured.update(kwargs); return R()
    import app.model as model, asyncio
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    asyncio.run(g.complete('run-aff',[{'role':'user','content':'test'}],role='master',force_provider='router',cycle=2,operation='planning'))
    assert captured['headers']['Foundry-Features']=='ModelRouterControls=V1Preview'
    assert captured['json']['routing_config']['session_affinity']['mode']=='sticky'
    assert captured['json']['routing_config']['session_affinity']['session_id']=='bp-master-run-aff'
    assert g.last_response['master']['session_affinity']['decision']=='retain'
    assert g.last_response['master']['routing_trace'][0]['attempts'][0]['result']['status']==200
    assert g.last_response['master']['provider_request_id']=='azure-req-123'
    assert g.last_response['master']['response_id']=='chat-1'


def test_model_router_retries_keep_same_logical_request_id(monkeypatch):
    monkeypatch.setenv('AZURE_ENDPOINT','https://example.openai.azure.com/openai/v1')
    monkeypatch.setenv('AZURE_API_KEY','test')
    from app.model import ModelGateway
    events=[]
    class B:
        async def emit(self,mid,typ,data): events.append((typ,data.copy()))
    g=ModelGateway(B())
    class R:
        def __init__(self,status): self.status_code=status; self.headers={'content-type':'application/json'}
        def json(self): return {'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}], 'model':'gpt-5-mini','usage':{'prompt_tokens':2,'completion_tokens':1,'total_tokens':3}}
        def raise_for_status(self): pass
    calls=[R(500),R(200)]
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,url,**kwargs): return calls.pop(0)
    import app.model as model, asyncio
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    async def noop(_): return None
    monkeypatch.setattr(asyncio,'sleep',noop)
    asyncio.run(g.complete('run-retry',[{'role':'user','content':'test'}],role='master',force_provider='router',cycle=1,operation='planning'))
    ids=[d['request_id'] for typ,d in events if typ in ('model.start','model.retry','model.finish')]
    assert len(set(ids))==1


def test_integration_health_does_not_500_when_hexstrike_is_offline():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    r=TestClient(main.app).get('/api/system/integrations')
    assert r.status_code==200
    body=r.json()
    assert 'hexstrike_mcp' in body
    assert 'usable' in body['hexstrike_mcp']

def test_final_ui_has_no_program_specific_avatar_rendering():
    js=Path('web/app.js').read_text()
    assert 'program-avatar large' not in js and 'program-avatar custom' not in js
    assert 'tool.install' in js or 'tool-install' in js

def test_env_example_contains_reference_endpoints():
    from pathlib import Path
    env=Path('.env.example').read_text()
    for value in [
        'AZURE_ENDPOINT=https://mr-bug-resource.openai.azure.com/openai/v1',
        'MODEL_ROUTER_URL=https://mr-bug-resource.services.ai.azure.com/api/projects/mr-bug',
        'LOCAL_MODEL_URL=http://10.0.0.1:1234/v1/chat/completions',
        'MEMORY_EMBEDDING_URL=http://10.0.0.1:1234/v1/embeddings',
        'BURP_MCP_URL=http://127.0.0.1:9876',
        'HEXSTRIKE_MCP_URL=http://127.0.0.1:8888',
    ]:
        assert value in env

def test_program_sidebar_returns_only_pinned_or_active(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'sidebar.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    a=c.post('/api/missions',json={'name':'Active Program','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False}).json()['id']
    b=c.post('/api/missions',json={'name':'Pinned Program','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False}).json()['id']
    # mission endpoint returns program id for pinning
    bp=c.get('/api/missions/'+b).json()['program']['id']
    assert c.post('/api/programs/'+bp+'/pin',json={'pinned':True}).json()['pinned'] is True
    rows=c.get('/api/programs?sidebar=1').json()
    names={x['name'] for x in rows}
    assert 'Pinned Program' in names
    # completed/failed old programs that are not pinned are omitted from sidebar.
    assert all(x.get('pinned') or x.get('active_run',{}).get('state') not in {'COMPLETED','FAILED','CANCELLED'} for x in rows)


def test_bountypilot_has_dedicated_execution_view():
    # The execution route and its render function stay alive for any
    # existing bookmark/history entry - renderExecution() is still real
    # code, it just renders Watchfloor's own content (that has always been
    # true: "Execution is intentionally a Watchfloor state, not a second
    # page"). What changed is that it is no longer *also* offered as a
    # permanently-visible, always-identical-looking duplicate entry in both
    # the sidebar and the in-page tab bar at once - that was the actual
    # navigation bug, not the route's existence.
    root=Path(__file__).resolve().parents[1]
    js=(root/'web/app.js').read_text()
    assert "if(view==='execution')return renderExecution(panel);" in js
    assert 'function renderExecution' in js

def test_v1035_mission_control_theme_settings_are_real_controls():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert "localStorage.getItem('bp-theme')" in js
    assert 'theme-light' in js and 'theme-dark' in css

def test_v1035_program_switcher_has_non_colliding_name_state_layout():
    css=Path('web/style.css').read_text()
    assert 'grid-template-areas:"dot name" "dot state"' in css
    assert '.program-open>small{grid-area:state' in css

def test_bountypilot_sidebar_has_connection_refresh_and_settings_controls():
    root=Path(__file__).resolve().parents[1]
    html=(root/'web/index.html').read_text(); js=(root/'web/app.js').read_text()
    assert 'id="bp-connection"' in html and 'id="bp-connection-refresh"' in html and 'id="bp-settings"' in html
    assert 'bp-connection-refresh' in js and 'bp-settings' in js

def test_bountypilot_theme_switches_complete_surface_classes():
    js=Path('web/app.js').read_text(); css=Path('web/style.css').read_text()
    assert 'theme-' in js
    assert 'body.theme-light' in css and 'body.theme-dark' in css

def test_burpmcp_protocol_compatibility_fallback_present():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    client=(root/'app/mcp_client.py').read_text()
    assert 'protocolVersion' in client
    assert 'sse' in client.lower()
    assert 'initialize' in client
    assert not (root/'forge').exists()

def test_local_worker_generation_budget_is_reasoning_safe(monkeypatch):
    monkeypatch.setenv('LOCAL_MODELS_ENABLED','true')
    monkeypatch.setenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
    monkeypatch.setenv('LOCAL_MODEL','qwen3-14b')
    monkeypatch.setenv('LOCAL_MODEL_MAX_TOKENS','1024')
    from app.model import ModelGateway
    import asyncio
    class B:
        async def emit(self,*a,**k): pass
    g=ModelGateway(B())
    captured={}
    class R:
        status_code=200
        headers={'content-type':'application/json'}
        is_success=True
        def json(self): return {'choices':[{'message':{'content':'OK'},'finish_reason':'stop'}]}
        def raise_for_status(self): return None
    class C:
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,**kwargs):
            return type('G',(),{'status_code':200,'headers':{'content-type':'application/json'},'is_success':True,'json':lambda self:{'models':[{'key':'qwen/qwen3-14b','loaded_instances':[{'id':'qwen/qwen3-14b'}]}]}})()
        async def post(self,url,**kwargs): captured.update(kwargs); return R()
    import app.model as model
    monkeypatch.setattr(model.httpx,'AsyncClient',lambda **kwargs:C())
    out=asyncio.run(g.complete('m',[{'role':'user','content':'Reply OK'}],role='worker'))
    assert out=='OK'
    assert captured['json']['max_tokens']==1024


def test_local_verification_budget_is_small_now_that_thinking_is_disabled(monkeypatch):
    # The historical 512-token floor this test used to enforce was a
    # workaround for Qwen3 spending the whole verify budget on hidden
    # reasoning before an empty response. test_local() now sends
    # chat_template_kwargs.enable_thinking=False (see
    # test_local_test_disables_thinking_to_avoid_wasted_tokens), which removes
    # the reasoning pass entirely for this call, so a small budget is no
    # longer a correctness risk - it is the whole point of the fix. This test
    # now guards the opposite regression: the budget should stay modest, not
    # silently balloon back toward hundreds of tokens per connectivity check.
    monkeypatch.delenv('MODEL_VERIFY_MAX_TOKENS', raising=False)
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    budget = ModelGateway(B()).verify_max_tokens
    assert 16 <= budget <= 128


def test_hexstrike_stdio_command_uses_server_endpoint(monkeypatch):
    from app.integrations import IntegrationRegistry
    monkeypatch.delenv('HEXSTRIKE_MCP_COMMAND', raising=False)
    r=IntegrationRegistry()
    assert '--server http://127.0.0.1:8888' in r.hexstrike_mcp_command
    assert '--debug' not in r.hexstrike_mcp_command
    assert r._clients['hexstrike_mcp'].cwd == '/home/kali/hexstrike-ai'
    # A real instance with a large registered tool catalog can take longer
    # than a few seconds to complete the initialize+tools/list handshake over
    # a subprocess pipe (observed in practice across a VM NAT hop), so this is
    # now a deliberately generous default rather than a tight one - see
    # HEXSTRIKE_MCP_HANDSHAKE_TIMEOUT in integrations.py.
    assert 15 <= r._clients['hexstrike_mcp'].timeout <= 30


def test_system_overview_exposes_memory_embedding_state():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    body=TestClient(main.app).get('/api/system/overview').json()
    assert 'memory' in body and 'embedding' in body['memory']
    assert {'enabled','model','total_items','embedded_items','pending_items'} <= set(body['memory']['embedding'])


def test_mission_autopilot_toggle_persists_setting_and_continue_can_resume():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    client=TestClient(main.app)
    created=client.post('/api/missions',json={'name':'Autopilot toggle test','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    assert created.status_code==200
    mid=created.json()['id']
    enabled=client.post(f'/api/missions/{mid}/autopilot',json={'enabled':True})
    assert enabled.status_code==200 and enabled.json()['ok'] is True and enabled.json()['autopilot'] is True
    snapshot=client.get(f'/api/missions/{mid}')
    assert snapshot.status_code==200 and snapshot.json()['config']['autopilot'] is True
    disabled=client.post(f'/api/missions/{mid}/autopilot',json={'enabled':False})
    assert disabled.status_code==200 and disabled.json()['autopilot'] is False
    snapshot=client.get(f'/api/missions/{mid}')
    assert snapshot.status_code==200 and snapshot.json()['config']['autopilot'] is False
