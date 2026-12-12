import json

def test_model_usage_records_cycle_latency_and_context(tmp_path):
    from app.store import Store
    s=Store(str(tmp_path/"u.sqlite"))
    s.mission(id="m",name="x",goal="g",scope="127.0.0.1",config={},state="BOOT")
    s.event("m","model.finish",{"role":"master","provider":"router","model":"model-router","cycle":3,"latency_ms":120,"context_chars":900,"usage":{"prompt_tokens":100,"completion_tokens":20,"total_tokens":120}})
    u=s.model_usage("m")
    assert u["cycles"][0]["cycle"]=="3"
    assert u["totals"]["avg_latency_ms"]==120
    assert u["totals"]["avg_context_chars"]==900

def test_store_incremental_analysis_cursor(tmp_path):
    from app.store import Store
    s=Store(str(tmp_path/"u.sqlite"))
    s.mission(id="m",name="x",goal="g",scope="127.0.0.1",config={},state="BOOT")
    s.setkv("m","analyzed_evidence_ids",["a","b"])
    assert s.getkv("m","analyzed_evidence_ids")==["a","b"]

def test_master_evidence_analysis_receives_full_raw_evidence(tmp_path):
    import asyncio
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.models import Evidence
    from app.engine import Engine

    class FakeModel:
        local_enabled=True
        last_provider={}
        last_error={}
        def __init__(self): self.prompts=[]
        async def complete(self,mid,messages,**kwargs):
            self.prompts.append(messages[-1]['content'])
            return '[]'

    s=Store(str(tmp_path/'evidence.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    tools=ToolGateway(p,b,s); model=FakeModel(); e=Engine(s,b,p,tools,model)
    s.mission(id='m',name='x',goal='g',scope='example.com',config={'program_details':'g'},state='EVIDENCE_PROCESSING')
    raw='IMPORTANT-UNIQUE-BUG-SIGNAL-' + ('x'*7000)
    ev=Evidence('tool-result','example.com',raw,'hash123',{'task_id':'t1'})
    s.save_evidence('m',ev)
    asyncio.run(e.analyze('m',{},1))
    assert raw in model.prompts[0]
    assert 'RAW EVIDENCE CONTINUES' not in model.prompts[0]


def test_worker_receives_exact_tool_result_before_next_local_step(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.models import Task
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0; self.prompts=[]
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1; self.prompts.append(messages[-1]['content'])
            if self.calls==1:
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'network.dns','args':{'host':'example.com'}}],'notes':'first'})
            return json.dumps({'status':'completed','tool_calls':[],'notes':'second'})
    class FakeTools:
        def catalog(self): return []
        async def call(self,mid,tool,args): return {'ok':True,'host':args['host'],'addresses':['203.0.113.10']}
        def summary(self,o): return {'status':None,'addresses':o.get('addresses')}
    s=Store(str(tmp_path/'worker.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    model=FakeModel(); orch=MasterOrchestrator(s,b,p,FakeTools(),model)
    task=Task('dns','Resolve','example.com',1,id='t1')
    task_spec={'id':'t1','kind':'dns','title':'Resolve','target':'example.com','allowed_tools':['network.dns'],'args':{}}
    executed,meta=asyncio.run(orch.worker_execute_batch('m',[task_spec],1))
    assert len(executed)==1 and executed[0]['raw']['addresses']==['203.0.113.10']
    assert '203.0.113.10' in model.prompts[1]
    assert meta['status']=='completed'


def test_worker_advisories_are_persisted_for_master(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1
            if self.calls==1:
                return json.dumps({'status':'completed','tool_calls':[],'notes':'observed auth surface','suggestions_for_master':['Consider reviewing the authenticated API surface next.']})
            return json.dumps({'status':'completed','tool_calls':[]})
    class FakeTools:
        def catalog(self): return []
        async def call(self,mid,tool,args): return {'ok':True}
        def summary(self,o): return {}
    s=Store(str(tmp_path/'advisory.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    orch=MasterOrchestrator(s,b,p,FakeTools(),FakeModel())
    task={'id':'t1','kind':'dns','title':'Resolve','target':'example.com','allowed_tools':['network.dns'],'args':{}}
    _,meta=asyncio.run(orch.worker_execute_batch('m',[task],1))
    assert meta['suggestions_for_master'][0].startswith('Consider reviewing')
    advisories=s.getkv('m','worker_advisories',[])
    assert advisories and 'authenticated API surface' in advisories[0]['text']


def test_worker_can_repeat_a_tool_when_the_package_requires_it(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1
            if self.calls < 3:
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'network.dns','args':{'host':'example.com'}}]})
            return json.dumps({'status':'completed','tool_calls':[]})
    class FakeTools:
        def catalog(self): return []
        def __init__(self): self.calls=0
        async def call(self,mid,tool,args): self.calls+=1; return {'ok':True,'addresses':['203.0.113.10']}
        def summary(self,o): return {}
    s=Store(str(tmp_path/'repeat.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    tools=FakeTools(); orch=MasterOrchestrator(s,b,p,tools,FakeModel())
    task={'id':'t1','kind':'dns','title':'Resolve twice','target':'example.com','allowed_tools':['network.dns'],'args':{}}
    executed,meta=asyncio.run(orch.worker_execute_batch('m',[task],1))
    assert tools.calls==2
    assert len(executed)==2
    assert meta['status']=='completed'

def test_worker_advisory_from_intermediate_iteration_is_persisted(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1
            if self.calls==1:
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'network.dns','args':{'host':'example.com'}}],'suggestions_for_master':['Review the DNS findings before expanding HTTP coverage.']})
            return json.dumps({'status':'completed','tool_calls':[]})
    class FakeTools:
        def catalog(self): return []
        async def call(self,mid,tool,args): return {'ok':True,'addresses':['203.0.113.10']}
        def summary(self,o): return {}
    s=Store(str(tmp_path/'intermediate-advisory.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    orch=MasterOrchestrator(s,b,p,FakeTools(),FakeModel())
    task={'id':'t1','kind':'dns','title':'Resolve','target':'example.com','allowed_tools':['network.dns'],'args':{}}
    _,meta=asyncio.run(orch.worker_execute_batch('m',[task],1))
    assert 'Review the DNS findings' in meta['suggestions_for_master'][0]
    assert s.getkv('m','worker_advisories')[0]['text'].startswith('Review the DNS findings')


def test_model_usage_separates_model_router_tokens_by_cycle(tmp_path):
    from app.store import Store
    s=Store(str(tmp_path/"router.sqlite"))
    s.mission(id="m",name="x",goal="g",scope="example.com",config={},state="BOOT")
    s.event("m","model.finish",{"role":"master","provider":"router","model":"model-router","cycle":1,"usage":{"prompt_tokens":900,"completion_tokens":100,"total_tokens":1000}})
    s.event("m","model.finish",{"role":"worker","provider":"local","model":"qwen3-14b","cycle":1,"usage":{"prompt_tokens":500,"completion_tokens":200,"total_tokens":700}})
    s.event("m","model.rate_limited",{"role":"master","provider":"router","cycle":2})
    u=s.model_usage("m")
    assert u["router"]["totals"]["total_tokens"]==1000
    assert u["router"]["totals"]["input_tokens"]==900
    assert u["router"]["totals"]["output_tokens"]==100
    assert u["router"]["totals"]["rate_limited"]==1
    assert u["router"]["cycles"][0]["cycle"]=="1"
    assert len(u["router"]["cycles"])==1

def test_model_request_ledger_correlates_retries_and_tools(tmp_path):
    from app.store import Store
    s=Store(str(tmp_path/'trace.sqlite'))
    s.mission(id='m',name='x',goal='g',scope='example.com',config={},state='EXECUTING')
    rid='req-test123'
    s.event('m','model.start',{'request_id':rid,'role':'worker','provider':'local','model':'qwen3-14b','cycle':2,'operation':'worker_work_package','message_count':2,'context_chars':1200})
    s.event('m','model.retry',{'request_id':rid,'role':'worker','provider':'local','attempt':1,'error':'timeout','cycle':2,'operation':'worker_work_package'})
    s.event('m','tool.start',{'model_request_id':rid,'tool':'network.nmap','args':{'host':'example.com'},'terminal_command':'nmap example.com'})
    s.event('m','tool.finish',{'model_request_id':rid,'tool':'network.nmap','ok':True,'latency_ms':42,'summary':{'status':'ok'}})
    s.event('m','model.finish',{'request_id':rid,'role':'worker','provider':'local','model':'qwen3-14b','cycle':2,'operation':'worker_work_package','latency_ms':900,'usage':{'prompt_tokens':100,'completion_tokens':50,'total_tokens':150,'completion_tokens_details':{'reasoning_tokens':20}},'served_model':'qwen3-14b'})
    rows=s.model_requests('m')
    assert len(rows)==1
    r=rows[0]
    assert r['request_id']==rid and r['status']=='SUCCESS'
    assert r['retries']==1 and r['total_tokens']==150
    assert r['tool_count']==1 and r['tools'][0]['tool']=='network.nmap'
    assert r['tools'][0]['status']=='SUCCESS'


def test_model_request_endpoint_is_exposed_in_ui_contract(tmp_path):
    from pathlib import Path
    js=Path(__file__).resolve().parents[1].joinpath('web','app.js').read_text()
    html=Path(__file__).resolve().parents[1].joinpath('web','index.html').read_text()
    assert '/model-requests?limit=120' in js
    assert 'live-model-phase' in html and 'renderModelRequestTrace' in js


def test_memory_api_returns_retrieval_graph_and_stats(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_PATH', str(tmp_path/'memory-api.sqlite'))
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c=TestClient(main.app)
    r=c.post('/api/missions',json={'name':'Memory','goal':'Authorized test','network_scope':'127.0.0.1','autopilot':False})
    assert r.status_code==200
    mid=r.json()['id']
    main.get_engine(mid).master.memory.upsert(mid,'run','Previous API run','API endpoint inventory',source_ids=['wp-1'],evidence_ids=['ev-1'])
    out=c.get(f'/api/missions/{mid}/memory?q=API').json()
    assert out['memory'] and out['stats']['items']>=1
    assert any(x['relation']=='supported_by' for x in out['graph'])


def test_master_session_affinity_can_be_program_scoped(tmp_path, monkeypatch):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        embedding_enabled=False
        async def complete(self,mid,messages,**kwargs):
            self.kwargs=kwargs
            return json.dumps({'continue_assessment':False,'reason':'operator stop','cycle_goal':'','tasks':[],'unresolved':[],'coverage':[]})
    s=Store(str(tmp_path/'program-session.sqlite')); s.create_program(id='p1',name='P',goal='g',briefing='Scope')
    s.mission(id='r1',name='R1',goal='g',config={'program_details':'Scope'},state='ACTIVE',program_id='p1')
    b=EventBus(s); p=Policy(Scope('example.com'),{}); m=FakeModel(); o=MasterOrchestrator(s,b,p,ToolGateway(p,b,s),m)
    monkeypatch.setenv('MODEL_ROUTER_SESSION_SCOPE','program')
    asyncio.run(o.decide('r1',1))
    assert m.kwargs['session_id']=='bp-master-p1'


def test_master_context_is_compiled_as_application_state_not_full_history(tmp_path):
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.orchestrator import MasterOrchestrator
    class Model: embedding_enabled=False
    s=Store(str(tmp_path/'context.sqlite')); s.create_program(id='p1',name='P',goal='api',briefing='Scope')
    s.mission(id='r1',name='R1',goal='api',config={'program_details':'Scope'},state='ACTIVE',program_id='p1')
    b=EventBus(s); p=Policy(Scope('example.com'),{}); o=MasterOrchestrator(s,b,p,ToolGateway(p,b,s),Model())
    ctx=o.compact_context('r1',1)
    assert ctx['context_meta']['architecture']=='application_stateful_facade_over_stateless_router'
    assert 'memory_context' in ctx and ctx['context_meta']['memory_budget_chars']>0

def test_worker_can_query_local_tool_knowledge_without_executing_target_tool(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator
    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0; self.prompts=[]
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1; self.prompts.append(messages[-1]['content'])
            if self.calls==1:
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'knowledge.search','args':{'query':'nmap service version detection','tools':['network.nmap']}}]})
            return json.dumps({'status':'completed','tool_calls':[]})
    class FakeTools:
        def catalog(self): return []
        async def call(self,mid,tool,args): raise AssertionError('knowledge search must not reach ToolGateway')
        def summary(self,o): return {}
    s=Store(str(tmp_path/'rag.sqlite')); b=EventBus(s); p=Policy(Scope('example.com'),{})
    orch=MasterOrchestrator(s,b,p,FakeTools(),FakeModel())
    task={'id':'t1','kind':'nmap','title':'Inspect services','target':'example.com','allowed_tools':['network.nmap'],'args':{}}
    executed,meta=asyncio.run(orch.worker_execute_batch('m',[task],1))
    assert executed==[]
    assert orch.tool_rag.search('nmap service version',tools=['network.nmap'])
    assert 'nmap -sV' in orch.tool_rag.search('nmap service version',tools=['network.nmap'])[0]['content']
    assert meta['status']=='completed'


def test_worker_can_select_a_different_available_tool_than_master_preference(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1
            if self.calls==1:
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'network.dns','args':{'host':'example.com'}}]})
            return json.dumps({'status':'completed','tool_calls':[]})

    class FakeTools:
        def __init__(self): self.calls=[]
        def catalog(self): return [{'tool':'network.nmap'},{'tool':'network.dns'}]
        async def call(self,mid,tool,args): self.calls.append((tool,args)); return {'ok':True,'addresses':['203.0.113.10']}
        def summary(self,o): return {'addresses':o.get('addresses')}

    s=Store(str(tmp_path/'worker-tool-choice.sqlite')); b=EventBus(s); p=Policy(Scope('example.com'),{})
    tools=FakeTools(); orch=MasterOrchestrator(s,b,p,tools,FakeModel())
    task={'id':'t1','kind':'nmap','title':'Enumerate','target':'example.com','preferred_tools':['network.nmap'],'args':{}}
    executed,_=asyncio.run(orch.worker_execute_batch('m',[task],1))
    assert executed and executed[0]['tool']=='network.dns'
    assert tools.calls[0][0]=='network.dns'


def test_tool_gateway_rejects_model_selected_out_of_scope_target(tmp_path):
    import asyncio
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway

    s=Store(str(tmp_path/'worker-target-gate.sqlite')); b=EventBus(s); p=Policy(Scope('example.com'),{})
    gateway=ToolGateway(p,b,s)
    called=[]
    async def fake_dns(args):
        called.append(args)
        return {'ok':True}
    gateway.dns=fake_dns
    out=asyncio.run(gateway.call('m','network.dns',{'host':'other.example.com'}))
    assert out['ok'] is False
    assert called==[]
    assert out['error']=='HOST_OUT_OF_SCOPE'
    assert out['authorization_status']=='requires_operator'


def test_worker_rag_returns_knowledge_and_then_allows_tool_continuation(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=True
        embedding_enabled=False
        last_provider={'worker':'local'}
        def __init__(self): self.calls=0; self.prompts=[]
        async def complete(self,mid,messages,**kwargs):
            self.calls+=1
            self.prompts.append(messages[-1]['content'])
            if self.calls==1:
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'knowledge.search','args':{'query':'nmap service version detection','tools':['network.nmap']}}]})
            if self.calls==2:
                assert 'nmap -sV' in self.prompts[-1]
                return json.dumps({'status':'continue','tool_calls':[{'task_id':'t1','tool':'network.nmap','args':{'host':'example.com'}}]})
            return json.dumps({'status':'completed','tool_calls':[]})

    class FakeTools:
        def __init__(self): self.calls=[]
        def catalog(self): return [{'tool':'network.nmap','description':'service/version inventory','available':True,'status':'READY'}]
        async def call(self,mid,tool,args):
            self.calls.append((tool,args))
            return {'ok':True,'stdout':'80/tcp open http'}
        def summary(self,o): return {'stdout_len':len(o.get('stdout',''))}

    async def run():
        s=Store(str(tmp_path/'rag-continuation.sqlite')); b=EventBus(s); p=Policy(Scope('example.com'),{})
        m=FakeModel(); t=FakeTools(); o=MasterOrchestrator(s,b,p,t,m)
        task={'id':'t1','kind':'nmap','title':'Service enumeration','target':'example.com','preferred_tools':['network.nmap'],'args':{}}
        executed,meta=await o.worker_execute_batch('m',[task],1)
        return m,t,executed,meta
    m,t,executed,meta=asyncio.run(run())
    assert m.calls==3
    assert t.calls and t.calls[0][0]=='network.nmap'
    assert len(executed)==1 and executed[0]['ok']
    assert meta['status']=='completed'


def test_tool_rag_indexes_live_capability_catalog(tmp_path):
    from app.store import Store
    from app.tool_knowledge import ToolKnowledgeRAG
    s=Store(str(tmp_path/'catalog-rag.sqlite'))
    rag=ToolKnowledgeRAG(s)
    rag.sync_capability_catalog([{
        'tool':'burp.scan.example',
        'description':'Run the discovered Burp MCP scan capability',
        'available':True,
        'status':'READY',
        'source':'burp_mcp',
        'input_schema':{'type':'object','properties':{'url':{'type':'string'}}}
    }])
    got=rag.search('Burp scan discovered capability',tools=['burp.scan.example'])
    assert got and got[0]['tool']=='burp.scan.example'
    assert got[0]['source_type']=='live-capability'

def test_worker_prompt_receives_persistent_memory(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.orchestrator import MasterOrchestrator

    class FakeModel:
        local_enabled=False
        last_request_id={}
        last_provider={}
        embedding_enabled=False
        async def complete(self,mid,messages,**kwargs):
            self.messages=messages
            self.last_request_id['worker']='fake-worker'
            self.last_provider['worker']='router'
            return json.dumps({'status':'completed','execution_summary':'completed','tool_calls':[],'suggestions_for_master':[]})

    class FakeTools:
        def catalog(self): return []
        async def call(self,*a,**k): return {'ok':True}
        def summary(self,x): return x

    async def run():
        store=Store(str(tmp_path/'pipeline.sqlite')); bus=EventBus(store); model=FakeModel(); tools=FakeTools(); policy=Policy(Scope('example.com'),{})
        master=MasterOrchestrator(store,bus,policy,tools,model)
        store.mission(id='m1',name='Worker Memory',goal='web assessment',scope='example.com',config={'network_scope':'example.com'},state='BOOT')
        master.memory.sync_worker_observation('m1',1,'wp-1','Found login and API routes','prior cycle',[{'tool':'network.httpx','ok':True,'summary':'live'}],['inspect API'], '')
        tasks=[{'id':'t1','kind':'http','title':'Inspect API','objective':'Inspect API routes','target':'https://example.com','preferred_tools':['network.http_get'],'args':{},'verification':'','worker_instructions':'Inspect'}]
        await master.worker_execute_batch('m1',tasks,2)
        payload=json.loads(model.messages[1]['content'])
        assert 'worker_memory' in payload
        assert any('API' in x['content'] for x in payload['worker_memory']['memories'])
        assert payload['memory_contract']['private_reasoning_persisted'] is False
    asyncio.run(run())

def test_missing_tool_creates_install_request_and_ui_resolution(tmp_path):
    import asyncio
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway

    class DummyIntegrations: pass
    async def run():
        store=Store(str(tmp_path/'install.sqlite')); bus=EventBus(store); policy=Policy(Scope('example.com'),{})
        tools=ToolGateway(policy,bus,store,DummyIntegrations())
        # Directly exercise the persistent approval record without touching apt.
        req=tools._request_install('m1','terminal.exec','ffuf')
        assert req['status']=='pending' and req['package']=='ffuf'
        rejected=await tools.resolve_install('m1',req['request_id'],'reject')
        assert rejected['ok'] and rejected['request']['status']=='rejected'
    asyncio.run(run())

def test_final_master_worker_rag_gateway_memory_simulation(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.orchestrator import MasterOrchestrator

    class FakeRouterWorker:
        local_enabled=True
        embedding_enabled=False
        last_request_id={}
        last_provider={}
        def __init__(self): self.calls=[]
        async def complete(self,mid,messages,**kwargs):
            self.calls.append((kwargs.get('role'),kwargs.get('operation'),messages))
            self.last_request_id[kwargs.get('role','worker')]='sim-'+str(len(self.calls))
            self.last_provider[kwargs.get('role','worker')]='router' if kwargs.get('role')=='master' else 'local'
            if kwargs.get('role')=='master':
                return json.dumps({'continue_assessment':True,'reason':'bounded simulation','decision_summary':'Run HTTP inspection for the stored domain.','cycle_goal':'Inspect the application surface','unresolved':[],'coverage':['web-entry'],'program_definition':{'summary':'example.com','authorization_claims':[{'kind':'host','target':'example.com','basis_quote':'In Scope: example.com'}],'ambiguities':[]},'tasks':[{'kind':'http','title':'Fetch application root','objective':'Inspect the application response','target':'https://example.com','priority':1,'preferred_tools':['network.http_get'],'args':{},'verification':'Record status and headers','worker_instructions':'Fetch the root endpoint and inspect the response.','sequence':1,'stop_conditions':[],'decision_points':[]}]})
            # First Worker turn retrieves tool knowledge, second executes HTTP, third completes.
            worker_turn=sum(1 for r,o,_ in self.calls if r=='worker' and o=='worker_work_package')
            if worker_turn==1:
                return json.dumps({'status':'continue','execution_summary':'Retrieved HTTP tool procedure.','tool_calls':[{'task_id':'t1','tool':'knowledge.search','args':{'query':'HTTP request headers response evidence curl'}}],'notes':'RAG lookup','suggestions_for_master':[]})
            if worker_turn==2:
                return json.dumps({'status':'continue','execution_summary':'Fetched application root.','tool_calls':[{'task_id':'t1','tool':'network.http_get','args':{}}],'notes':'HTTP result collected','suggestions_for_master':[]})
            return json.dumps({'status':'completed','execution_summary':'Completed HTTP inspection.','tool_calls':[],'notes':'Final Worker report','suggestions_for_master':['Application response is available for Master analysis.']})

    async def run():
        store=Store(str(tmp_path/'final-sim.sqlite'));bus=EventBus(store);model=FakeRouterWorker();scope=Scope('https://example.com/');policy=Policy(scope,{})
        tools=ToolGateway(policy,bus,store,None)
        async def fake_http_get(args): return {'ok':True,'status':200,'headers':{'content-type':'text/html'},'content_type':'text/html','body':'simulation-body','url':args['url']}
        tools.http_get=fake_http_get
        master=MasterOrchestrator(store,bus,policy,tools,model)
        store.mission(id='sim',name='Final Simulation',goal='authorized web assessment',scope='https://example.com/',config={'program_details':'In Scope: example.com','network_scope':'https://example.com/','autopilot':False},state='BOOT')
        master.memory.sync_briefing('sim','In Scope: example.com',program_id='program-sim')
        decision=await master.decide('sim',1)
        assert decision.tasks and decision.tasks[0].get('target')=='https://example.com'
        # The Master request is reconstructed from persistent state, not model-side memory.
        master_prompt=model.calls[0][2][1]['content']
        assert 'memory_context' in master_prompt and 'Original Program Briefing' in master_prompt
        await master.worker_execute_batch('sim', [dict(id='t1', **decision.tasks[0])], 1)
        worker_prompts=[x[2][1]['content'] for x in model.calls if x[0]=='worker']
        assert any('worker_memory' in p and 'memory_contract' in p for p in worker_prompts)
        assert any('tool_knowledge' in p or 'HTTP' in p for p in worker_prompts)
        # Worker observation is durable and retrievable for the next cycle.
        worker_mem=master.memory.worker_context_packet('sim','HTTP inspection application response',budget_chars=5000,retrieval_limit=12)
        assert any(x['kind']=='worker' for x in worker_mem['memories'])
        # Target-only authorization: every application path remains in scope; another domain is rejected.
        assert policy.check('network.http_get',{'url':'https://example.com/dashboard'})[0]
        assert not policy.check('network.http_get',{'url':'https://evil.example.net/dashboard'})[0]
        # Gateway physically executed the authorized tool and the evidence/result path is visible in events.
        event_types=[x['type'] for x in store.events('sim')]
        assert 'worker.knowledge_result' in event_types and 'tool.finish' in event_types and 'worker.report' in event_types
        assert len(store.memory_items('sim',program=True))>0
        return {'master_calls':len([x for x in model.calls if x[0]=='master']),'worker_calls':len(worker_prompts),'events':len(event_types),'memory_items':len(store.memory_items('sim',program=True))}
    result=asyncio.run(run())
    assert result['master_calls']==1 and result['worker_calls']>=3 and result['memory_items']>0

def test_worker_rag_is_explicitly_on_demand(tmp_path):
    from pathlib import Path
    text=Path('app/orchestrator.py').read_text()
    assert 'Use knowledge.search ONLY when your model knowledge is insufficient' in text
    assert 'do not call it merely to confirm information you already know' in text


def test_tool_rag_contains_advanced_security_knowledge(tmp_path):
    from app.store import Store
    from app.tool_knowledge import ToolKnowledgeRAG
    s=Store(str(tmp_path/'advanced-rag.sqlite'))
    rag=ToolKnowledgeRAG(s)
    expected={'rustscan','masscan','tlsx','uncover','alterx','asnmap','interactsh','netexec','impacket','mitmproxy','bloodhound','responder','puredns','kiterunner','trivy','semgrep'}
    rows=s.db.execute('SELECT DISTINCT tool FROM tool_knowledge WHERE tool IN (%s)' % ','.join('?'*len(expected)), tuple(expected)).fetchall()
    assert {r['tool'] for r in rows} == expected
    assert rag.search('fast port scanning and nmap chaining',tools=['rustscan'])[0]['tool']=='rustscan'
    assert rag.search('out of band DNS HTTP callback interactions',tools=['interactsh'])[0]['tool']=='interactsh'
    assert rag.search('SMB LDAP WinRM Windows network assessment',tools=['netexec'])[0]['tool']=='netexec'
    assert rag.search('TLS SAN certificate cipher inspection',tools=['tlsx'])[0]['tool']=='tlsx'
