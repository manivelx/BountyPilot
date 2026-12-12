import asyncio,json
from app.store import Store
from app.events import EventBus
from app.scope import Scope
from app.policy import Policy
from app.tools import ToolGateway
from app.model import ModelGateway
from app.engine import Engine

def test_engine_has_no_legacy_controller_planner():
    from app.engine import Engine
    assert not hasattr(Engine, 'plan')
    assert not hasattr(Engine, 'replan')
    assert not hasattr(Engine, 'execute_task')

def test_package_uses_current_version():
    import app
    assert app.__version__=='12.0.2'

def test_waiting_for_operator_state_exists():
    from app.models import State
    assert State.WAITING_FOR_OPERATOR.value == 'WAITING_FOR_OPERATOR'


def test_queued_work_resumes_through_worker_gateway(tmp_path):
    import asyncio
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.model import ModelGateway
    from app.models import Task
    from app.engine import Engine
    from app.orchestrator import MasterDecision

    class FakeModel:
        local_enabled = True
        def clear_cancel(self, mid): pass
        def inference_verified(self, provider): return True
        def cancel(self, mid): pass
        last_provider = {'worker': 'local'}

    s=Store(str(tmp_path/'queued.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    eng=Engine(s,b,p,ToolGateway(p,b,s),FakeModel())
    s.mission(id='m',name='Queued',goal='g',scope='example.com',config={'autopilot':True,'network_scope':'example.com'},state='BOOT')
    t=Task('dns','Resolve','example.com',1,id='t1')
    t.result_summary={'objective':'resolve host','allowed_tools':['network.dns'],'verification':'check result','worker_instructions':'resolve it','sequence':1,'master_args':{}}
    s.save_task('m',t)

    async def decide(mid,cycle,completion_challenge=False):
        return MasterDecision(True,'', 'queued recovery', [], [], [])
    async def worker(mid,tasks,cycle):
        return [{'task_id':'t1','tool':'network.dns','ok':True,'summary':{'addresses':['203.0.113.10']},'raw':{'ok':True,'addresses':['203.0.113.10']}}], {'status':'completed','suggestions_for_master':[]}
    async def noop_analyze(*args,**kwargs): pass
    async def noop_verify(*args,**kwargs): pass
    eng.master.decide=decide
    eng.master.worker_execute_batch=worker
    eng.analyze=noop_analyze
    eng.verify_findings=noop_verify
    eng.verified_findings=lambda mid: True

    asyncio.run(eng.run('m'))
    assert s.get_mission('m')['state']=='COMPLETED'
    row=s.tasks('m')[0]
    assert __import__('json').loads(row['data'])['status']=='done'
    assert len(s.evidence('m'))==1


def test_legacy_cancelled_run_is_resumable_after_manual_stop_migration(tmp_path):
    from app.models import State
    s=Store(str(tmp_path/'legacy.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local'}
        def clear_cancel(self,mid): pass
        def inference_verified(self,provider): return True
        def cancel(self,mid): pass
    eng=Engine(s,b,p,ToolGateway(p,b,s),FakeModel())
    s.mission(id='legacy',name='Legacy',goal='g',scope='example.com',config={'network_scope':'example.com'},state=State.CANCELLED.value)
    asyncio.run(b.emit('legacy','mission.error',{'error':'CANCELLED','state':'CANCELLED'}))
    assert eng.legacy_cancelled_resumable('legacy') is True
    async def restore():
        return eng.restore_legacy_cancelled('legacy')
    assert asyncio.run(restore()) is True
    assert s.get_mission('legacy')['state']==State.WAITING_FOR_OPERATOR.value



def test_work_package_lifecycle_event_order(tmp_path):
    import asyncio, json
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.engine import Engine

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local','master':'router'}
        def __init__(self): self.master_calls=0; self.worker_calls=0
        def clear_cancel(self,mid): pass
        def cancel(self,mid): pass
        def inference_verified(self,p): return True
        async def complete(self,mid,messages,**kwargs):
            if kwargs.get('role')=='master':
                self.master_calls+=1
                if self.master_calls==1:
                    return json.dumps({'continue_assessment':True,'reason':'enumerate','cycle_goal':'enumerate DNS','unresolved':[],'coverage':['dns'],'tasks':[{'kind':'dns','title':'Resolve authorized host','objective':'resolve host','target':'example.com','priority':1,'allowed_tools':['network.dns'],'args':{},'verification':'record address','worker_instructions':'resolve','sequence':1,'stop_conditions':[],'decision_points':[]}]})
                return json.dumps({'continue_assessment':False,'reason':'no more bounded work','cycle_goal':'','unresolved':['review later'],'coverage':['dns'],'tasks':[]})
            self.worker_calls+=1
            if self.worker_calls==1:
                pkg=json.loads(messages[-1]['content']); tid=pkg['work_package'][0]['id']
                return json.dumps({'status':'continue','tool_calls':[{'task_id':tid,'tool':'network.dns','args':{'host':'example.com'}}],'suggestions_for_master':['Review the DNS result next.']})
            return json.dumps({'status':'completed','tool_calls':[],'suggestions_for_master':['Review the DNS result next.']})

    class FakeTools:
        def __init__(self,bus): self.bus=bus
        def catalog(self): return [{'tool':'network.dns'}]
        async def call(self,mid,tool,args):
            await self.bus.emit(mid,'tool.policy',{'tool':tool,'allowed':True})
            await self.bus.emit(mid,'tool.start',{'tool':tool,'terminal_command':'dig +short example.com'})
            out={'ok':True,'addresses':['203.0.113.10'],'host':args['host']}
            await self.bus.emit(mid,'tool.finish',{'tool':tool,'ok':True,'summary':{'addresses':out['addresses']}})
            return out
        def summary(self,o): return {'addresses':o.get('addresses'),'status':o.get('status')}

    async def run_case():
        s=Store(str(tmp_path/'lifecycle.sqlite')); b=EventBus(s); p=Policy(Scope('example.com'),{})
        eng=Engine(s,b,p,FakeTools(b),FakeModel())
        s.mission(id='m',name='Pipeline',goal='g',scope='example.com',config={'network_scope':'example.com','autopilot':True},state='BOOT')
        async def noop(*a,**k): pass
        eng.analyze=noop; eng.verify_findings=noop; eng.verified_findings=lambda mid: False
        await eng.run('m')
        return [x['type'] for x in s.events('m')], s

    ev,s=asyncio.run(run_case())
    required=['master.plan_ready','work_package.started','worker.started','tool.policy','tool.start','tool.finish','worker.tool_result','worker.suggestion','worker.report','task.completed','evidence.added','work_package.completed','cycle.completed','master.completion_proposed','autopilot.awaiting_operator','run.idle']
    assert all(x in ev for x in required), (required,ev)
    assert ev.index('master.plan_ready') < ev.index('work_package.started') < ev.index('worker.started')
    assert ev.index('worker.started') < ev.index('task.completed') < ev.index('work_package.completed') < ev.index('cycle.completed')
    assert ev.index('cycle.completed') < ev.index('master.completion_proposed') < ev.index('autopilot.awaiting_operator') < ev.index('run.idle')
    assert s.getkv('m','worker_advisories')[0]['text']=='Review the DNS result next.'
    assert s.get_mission('m')['state']=='WAITING_FOR_OPERATOR'


def test_autopilot_off_pauses_at_cycle_boundary_after_current_work_package(tmp_path):
    from app.models import Task, State
    from app.orchestrator import MasterDecision

    class FakeModel:
        local_enabled=True
        last_provider={'worker':'local','master':'router'}
        def clear_cancel(self, mid): pass
        def inference_verified(self, provider): return True
        def cancel(self, mid): pass

    s=Store(str(tmp_path/'autopilot-pause.sqlite')); b=EventBus(s); sc=Scope('example.com'); p=Policy(sc,{})
    eng=Engine(s,b,p,ToolGateway(p,b,s),FakeModel())
    s.mission(id='m',name='Autopilot pause',goal='g',scope='example.com',config={'autopilot':True,'network_scope':'example.com'},state='BOOT')
    task=Task('dns','Resolve','example.com',1,id='t1')
    task.result_summary={'objective':'resolve host','preferred_tools':['network.dns'],'verification':'record address','worker_instructions':'resolve it','sequence':1,'master_args':{}}
    s.save_task('m',task)

    async def decide(mid,cycle,completion_challenge=False):
        cfg=json.loads(s.get_mission(mid)['config']);cfg['autopilot']=False;s.update_mission_config(mid,cfg)
        return MasterDecision(True,'','queued recovery',[],[],[])
    async def worker(mid,tasks,cycle):
        return [{'task_id':'t1','tool':'network.dns','ok':True,'summary':{'addresses':['203.0.113.10']},'raw':{'ok':True,'addresses':['203.0.113.10']}}], {'status':'completed','suggestions_for_master':[]}
    async def noop(*args,**kwargs): pass
    eng.master.decide=decide
    eng.master.worker_execute_batch=worker
    eng.analyze=noop
    eng.verify_findings=noop
    eng.verified_findings=lambda mid: False

    asyncio.run(eng.run('m'))
    assert s.get_mission('m')['state']==State.WAITING_FOR_OPERATOR.value
    event_types=[event['type'] for event in s.events('m')]
    assert 'work_package.completed' in event_types
    assert 'cycle.completed' in event_types
    assert 'autopilot.paused' in event_types
    assert json.loads(s.tasks('m')[0]['data'])['status']=='done'
    assert len(s.evidence('m'))==1
