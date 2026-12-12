import asyncio,json,os,uuid,time,socket,shutil
import hmac,hashlib,getpass,platform
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI,WebSocket,Header,HTTPException
from fastapi.responses import HTMLResponse,PlainTextResponse,FileResponse
from fastapi.staticfiles import StaticFiles
from .store import Store
from .events import EventBus
from .scope import Scope
from .policy import Policy
from .tools import ToolGateway
from .model import ModelGateway
from .engine import Engine
from .integrations import IntegrationRegistry
from .program import parse_program,derive_program_name
from .domain import ScopeRevision
from .knowledge_promotion import KnowledgePromotionService,PromotionError,sanitize_publishable_text
from . import __version__
from .context import redact_value


ROOT=Path(__file__).resolve().parent.parent; os.chdir(ROOT)

def _persistent_db_path():
    configured=os.getenv('DB_PATH','').strip()
    if configured and configured != 'data/agent.db':
        return configured
    persistent=Path.home()/'.bountypilot'/'agent.db'
    legacy=ROOT/'data'/'agent.db'
    persistent.parent.mkdir(parents=True,exist_ok=True)
    if not persistent.exists() and legacy.exists():
        import shutil
        for suffix in ('','-wal','-shm'):
            src=Path(str(legacy)+suffix)
            if src.exists(): shutil.copy2(src,Path(str(persistent)+suffix))
    return str(persistent)

app=FastAPI(title='BountyPilot Program Control',version=__version__);app.mount('/static',StaticFiles(directory='web'),name='static')

_runtime_cpu_prev = None
_runtime_cpu_ts = 0.0
_runtime_status_cache = None
_runtime_status_cache_ts = 0.0

def _read_cpu_counters():
    try:
        first = Path('/proc/stat').read_text(encoding='utf8').splitlines()[0].split()
        vals = list(map(int, first[1:]))
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return total, idle
    except Exception:
        return None

def _default_ipv4():
    try:
        routes = Path('/proc/net/route').read_text(encoding='utf8').splitlines()[1:]
        iface = next((row.split()[0] for row in routes if len(row.split()) > 1 and row.split()[1] == '00000000'), None)
        if iface:
            import fcntl, struct
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                raw = fcntl.ioctl(sock.fileno(), 0x8915, struct.pack('256s', iface.encode()[:15]))[20:24]
                return socket.inet_ntoa(raw)
            finally:
                sock.close()
    except Exception:
        pass
    return '127.0.0.1'

def _os_release():
    values = {}
    try:
        for line in Path('/etc/os-release').read_text(encoding='utf8').splitlines():
            if '=' in line:
                key, value = line.split('=', 1)
                values[key] = value.strip().strip('"')
    except Exception:
        pass
    return values


def _windows_memory_stats():
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ('dwLength', ctypes.c_ulong),
                ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong),
                ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong),
                ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong),
                ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return int(stat.ullTotalPhys), int(stat.ullAvailPhys)
    except Exception:
        pass
    return None, None


def _runtime_snapshot():
    global _runtime_cpu_prev, _runtime_cpu_ts, _runtime_status_cache, _runtime_status_cache_ts
    now = time.time()
    if _runtime_status_cache is not None and now - _runtime_status_cache_ts < 4:
        return _runtime_status_cache
    cpu = _read_cpu_counters()
    cpu_percent = None
    if cpu and _runtime_cpu_prev:
        total_delta = cpu[0] - _runtime_cpu_prev[0]
        idle_delta = cpu[1] - _runtime_cpu_prev[1]
        if total_delta > 0:
            cpu_percent = round(max(0.0, min(100.0, (1 - idle_delta / total_delta) * 100)), 1)
    if cpu_percent is None:
        try:
            cpu_percent = round(max(0.0, min(100.0, (os.getloadavg()[0] / max(1, os.cpu_count() or 1)) * 100)), 1)
        except Exception:
            cpu_percent = None
    _runtime_cpu_prev = cpu
    _runtime_cpu_ts = now
    mem_total = mem_available = None
    try:
        mem = {}
        for line in Path('/proc/meminfo').read_text(encoding='utf8').splitlines():
            key, value = line.split(':', 1)
            mem[key] = int(value.strip().split()[0]) * 1024
        mem_total = mem.get('MemTotal')
        mem_available = mem.get('MemAvailable', mem.get('MemFree', 0))
    except Exception:
        pass
    if mem_total is None or mem_available is None:
        mem_total, mem_available = _windows_memory_stats()
    disk = shutil.disk_usage('/')
    osr = _os_release()
    kernel = os.uname().release if hasattr(os, 'uname') else platform.uname().release
    architecture = os.uname().machine if hasattr(os, 'uname') else platform.machine()
    if not architecture:
        architecture = platform.machine() or ''
    try:
        vm_product = Path('/sys/class/dmi/id/product_name').read_text(encoding='utf8').strip()
    except Exception:
        vm_product = ''
    ram_used = (mem_total - mem_available) if mem_total is not None and mem_available is not None else None
    out = {
        'ok': True,
        'state': 'RUNNING',
        'host_ip': _default_ipv4(),
        'os_name': osr.get('PRETTY_NAME') or osr.get('NAME') or 'Linux',
        'kernel': kernel,
        'architecture': architecture,
        'cpu_percent': cpu_percent,
        'cpu_count': os.cpu_count() or 1,
        'ram_total_bytes': mem_total,
        'ram_used_bytes': ram_used,
        'ram_percent': round((ram_used / mem_total) * 100, 1) if mem_total else None,
        'disk_total_bytes': disk.total,
        'disk_used_bytes': disk.used,
        'disk_percent': round((disk.used / disk.total) * 100, 1) if disk.total else None,
        'virtualization': vm_product or 'Linux runtime',
        'timestamp': now,
    }
    _runtime_status_cache = out
    _runtime_status_cache_ts = now
    return out
store=Store(_persistent_db_path());store.recover_interrupted();bus=EventBus(store);engines={};model_gateway=ModelGateway(bus);integration_registry=IntegrationRegistry()

def make_engine(config):
    sc=Scope(config.get('network_scope',''),config.get('code_scope',''),config.get('exclusions',''));pol=Policy(sc,config);return sc,pol,Engine(store,bus,pol,ToolGateway(pol,bus,store,integration_registry),model_gateway)
def get_engine(mid):
    if mid in engines:return engines[mid]
    m=store.get_mission(mid)
    if not m:return None
    cfg=json.loads(m['config'] or '{}');_,_,eng=make_engine(cfg);engines[mid]=eng;return eng

def _new_scope_revision(pid,cfg,briefing=None,basis='program_configuration'):
    previous=store.latest_scope_revision(pid)
    revision=ScopeRevision(
        program_id=pid,
        network_scope=str(cfg.get('network_scope','') or ''),
        code_scope=str(cfg.get('code_scope','') or ''),
        exclusions=str(cfg.get('exclusions','') or ''),
        basis=str(basis or 'program_configuration'),
        version=(int(previous['version'])+1) if previous else 1,
        rules=str(cfg.get('rules','') or ''),
        rate_limit=str(cfg.get('rate_limit','') or ''),
        forbidden_actions=str(cfg.get('forbidden_actions','') or ''),
        briefing=str(briefing if briefing is not None else cfg.get('program_details','') or ''),
        config=dict(cfg),
    )
    return revision

def _persist_program_scope(pid,cfg,briefing,basis):
    revision=_new_scope_revision(pid,cfg,briefing,basis)
    cfg['scope_revision_id']=revision.id; revision.config=dict(cfg)
    store.save_scope_revision(revision)
    store.update_program_config(pid,cfg)
    store.update_program_briefing(pid,briefing)
    return revision

def _authorization_decisions(mid):
    decisions=list(store.getkv(mid,'authorization_decisions',[]) or [])
    seen={str(x.get('decision_id')) for x in decisions if isinstance(x,dict)}
    for row in store.authorization_records(mid):
        rid=str(row['id'])
        if rid in seen:continue
        decisions.append({'decision_id':rid,'proposal_id':row['proposal_id'] or '',
            'target':row['target'] or '', 'action':row['action'] or 'execute',
            'status':row['status'] or 'requires_operator','reason':row['reason'] or '',
            'authorization_basis':row['basis'] or '', 'created_at':row['created'],
            'resolved_at':row['resolved'],'source':'authorization_record'})
    return decisions[-150:]

def _backfill_work_packages_from_events(mid, event_rows, mission_plan=None):
    """Reconstruct persisted Work Package records for missions created before WP persistence.

    Event history is authoritative; this only restores the structured projection so the UI/API
    can distinguish Work Packages from Tasks. It never invents executable commands or targets.
    """
    existing=store.work_packages(mid)
    if existing:
        return existing
    started={}
    completed={}
    for row in event_rows:
        et=str(row.get('type') or '')
        d=row.get('data') or {}
        if et=='work_package.started':
            wp_id=str(d.get('work_package_id') or '').strip()
            if not wp_id: continue
            tasks=d.get('tasks') if isinstance(d.get('tasks'),list) else []
            started[wp_id]={
                'cycle':int(d.get('cycle') or 0),
                'state':'executing',
                'objective':str((mission_plan or {}).get('cycle_goal') or (mission_plan or {}).get('goal') or ''),
                'contract':{'tasks':tasks,'objective':str((mission_plan or {}).get('cycle_goal') or '')},
                'sha256':str(d.get('work_package_sha256') or ''),
            }
        elif et in {'work_package.completed','worker.report','worker.finished'}:
            wp_id=str(d.get('work_package_id') or '').strip()
            if wp_id:
                status=str(d.get('status') or 'completed').lower()
                completed[wp_id]={'state':status if status in {'completed','partial','blocked','failed','unknown'} else 'completed','result':dict(d)}
    if not started:
        return []
    for wp_id,item in sorted(started.items(), key=lambda kv:(kv[1].get('cycle',0),kv[0])):
        done=completed.get(wp_id)
        state=done['state'] if done else item['state']
        try:
            store.save_work_package(mid,wp_id,item['cycle'],state,item['objective'],item['contract'],item['sha256'],'','',done['result'] if done else {})
        except Exception:
            # Projection repair must never break mission reads.
            continue
    return store.work_packages(mid)

def _mission_lifecycle(mid,mission_row):
    eng=get_engine(mid)
    stopped=bool(store.getkv(mid,'stop_requested',False))
    stop_status=str(store.getkv(mid,'stop_status','none') or 'none')
    state=str(mission_row['state'] or '')
    terminal=state in {'COMPLETED','FAILED','CANCELLED'}
    unknown=any(r['status'] in {'unknown','started'} for r in store.execution_attempts(mid))
    return {'running':bool(eng and eng.is_running(mid)),'stop_requested':stopped,
        'stop_status':stop_status,'stop_epoch':int(store.getkv(mid,'stop_epoch',0) or 0),
        'wait_reason':str(store.getkv(mid,'wait_reason','') or ''),
        'can_continue':bool(not terminal and not (eng and eng.is_running(mid)) and not unknown),
        'can_stop':bool(not terminal and (not eng or eng.is_running(mid) or not stopped)),
        'execution_outcome_unknown':unknown}

@app.get('/')
async def index():return HTMLResponse(Path('web/workbench.html').read_text(encoding='utf8').replace('__BP_VERSION__',__version__))
@app.get('/favicon.ico')
async def favicon():return PlainTextResponse('',status_code=204)
@app.get('/health')
async def health():return {'ok':True,'product':'BountyPilot','version':__version__,'missions':len(store.missions())}
@app.get('/api/program/parse')
async def parse(body:str=''):return parse_program(body)
@app.get('/api/models/health')
async def model_health(force:bool=False):return await model_gateway.health(force=bool(force))
@app.get('/api/runtime/status')
async def runtime_status():
    return await asyncio.to_thread(_runtime_snapshot)

@app.get('/api/system/health')
async def system_health(force:bool=False):
    # Single authoritative provider/integration snapshot used by the header and
    # Models & Tools page. Normal reads use the existing backend caches; only an
    # explicit refresh asks the providers again.
    m,i=await asyncio.gather(model_gateway.health(force=bool(force)),integration_registry.health(force=bool(force)))
    return {'models':m,'integrations':i,'version':__version__}
async def _resume_waiting_runs_after_provider_change():
    resumed=[]
    master_ready = model_gateway.inference_verified(model_gateway.master_provider())
    if not master_ready or (model_gateway.local_enabled and not model_gateway.inference_verified('local')):
        return resumed
    for p in store.programs():
        rid=p['active_run_id']
        if not rid: continue
        m=store.get_mission(rid)
        if not m or m['state']!='WAITING_FOR_MASTER': continue
        eng=get_engine(rid)
        if eng and not eng.is_running(rid):
            await bus.emit(rid,'run.requested',{'reason':'provider_verification_completed','state':m['state']})
            asyncio.create_task(eng.run(rid)); resumed.append(rid)
    return resumed

@app.post('/api/models/test')
async def model_test(provider:str='router'):
    if provider=='local': result=await model_gateway.test_local()
    elif provider=='astra': return {'ok':False,'error':'ASTRA_NOT_A_BOUNTYPILOT_PROVIDER','resumed_runs':[]}
    else: result=await model_gateway.test_router()
    result['resumed_runs']=[]
    return result
@app.post('/api/models/test-local')
async def model_test_local():
    result=await model_gateway.test_local()
    result['resumed_runs']=[]
    return result
@app.get('/api/models/usage')
async def model_usage(mid:str=''):
    return store.model_usage(mid or None)

def _review_operator(review_key):
    configured=os.getenv('KNOWLEDGE_REVIEW_KEY','').strip()
    if not configured:
        raise HTTPException(status_code=503,detail='KNOWLEDGE_REVIEW_KEY_NOT_CONFIGURED')
    if not review_key or not hmac.compare_digest(configured,review_key):
        raise HTTPException(status_code=403,detail='KNOWLEDGE_REVIEW_AUTHENTICATION_REQUIRED')
    return os.getenv('KNOWLEDGE_REVIEWER_NAME','').strip() or getpass.getuser() or 'local-operator'

def _program_source_inventory(pid):
    program=store.get_program(pid)
    if not program:return None
    record_ids=set()
    targets=[]
    for mission in store.program_runs(pid):
        mid=mission['id']
        for table in ('tasks','evidence','findings'):
            for row in getattr(store,table)(mid):
                try:
                    item=json.loads(row['data'] or '{}')
                    if item.get('id'):record_ids.add(str(item['id']))
                except Exception:pass
        for row in store.observations(mid):record_ids.add(str(row['id']))
        for row in store.authorization_records(mid):record_ids.add(str(row['id']))
    cfg=json.loads(program['config'] or '{}')
    scope=Scope(cfg.get('network_scope',''),cfg.get('code_scope',''),cfg.get('exclusions',''))
    targets.extend(scope.hosts); targets.extend(scope.urls); targets.extend(scope.repo_urls)
    return program,record_ids,tuple(dict.fromkeys(str(x) for x in targets if x))

@app.get('/api/knowledge')
async def knowledge_catalog(limit:int=100):
    return {'items':store.active_knowledge_publications(limit=max(1,min(int(limit),1000)))}

@app.post('/api/knowledge/candidates')
async def knowledge_candidate(body:dict):
    inventory=_program_source_inventory(str(body.get('source_program_id','')).strip())
    if not inventory:return {'ok':False,'error':'SOURCE_PROGRAM_NOT_FOUND'}
    program,record_ids,targets=inventory
    source_ids=[str(x).strip() for x in body.get('source_record_ids',[]) if str(x).strip()] if isinstance(body.get('source_record_ids',[]),list) else []
    if not source_ids or any(x not in record_ids for x in source_ids):return {'ok':False,'error':'SOURCE_RECORDS_MUST_BELONG_TO_PROGRAM'}
    service=KnowledgePromotionService(store)
    try:
        candidate=service.submit_candidate(knowledge_key=body.get('knowledge_key',''),title=body.get('title',''),content=body.get('content',''),limitations=body.get('limitations',''),source_program_id=program['id'],source_record_ids=source_ids,source_targets=targets)
    except PromotionError as exc:return {'ok':False,'error':str(exc)}
    return {'ok':True,'candidate_id':candidate.candidate_id,'knowledge_key':candidate.knowledge_key,'content_sha256':candidate.content_sha256,'status':'awaiting_human_review'}

@app.get('/api/knowledge/candidates/{candidate_id}')
async def knowledge_candidate_detail(candidate_id:str,review_key:str=Header(default='',alias='X-BountyPilot-Review-Key')):
    _review_operator(review_key)
    candidate=store.get_candidate(candidate_id)
    if not candidate:return {'ok':False,'error':'PROMOTION_CANDIDATE_NOT_FOUND'}
    return {'ok':True,'candidate':{**candidate.__dict__,'lineage':candidate.lineage.__dict__}}

@app.post('/api/knowledge/candidates/{candidate_id}/review')
async def knowledge_candidate_review(candidate_id:str,body:dict,review_key:str=Header(default='',alias='X-BountyPilot-Review-Key')):
    reviewer=_review_operator(review_key)
    service=KnowledgePromotionService(store)
    try:
        candidate=service.review_candidate(candidate_id,reviewer_id=reviewer,approved=bool(body.get('approved')),note=str(body.get('note','')))
    except PromotionError as exc:return {'ok':False,'error':str(exc)}
    return {'ok':True,'candidate_id':candidate.candidate_id,'approved':candidate.review.approved,'reviewer_id':candidate.review.reviewer_id}

@app.post('/api/knowledge/candidates/{candidate_id}/regression')
async def knowledge_candidate_regression(candidate_id:str,review_key:str=Header(default='',alias='X-BountyPilot-Review-Key')):
    _review_operator(review_key)
    candidate=store.get_candidate(candidate_id)
    if not candidate:return {'ok':False,'error':'PROMOTION_CANDIDATE_NOT_FOUND'}
    lineage=candidate.lineage
    passed=all(sanitize_publishable_text(text,lineage)==text for text in (candidate.title,candidate.content,candidate.limitations))
    try:result=KnowledgePromotionService(store).record_regression_result(candidate_id,run_id='synthetic-'+uuid.uuid4().hex,suite_id='publication-safety-v1',passed=passed,is_synthetic=True)
    except PromotionError as exc:return {'ok':False,'error':str(exc)}
    latest=result.regression_results[-1]
    return {'ok':True,'candidate_id':candidate_id,'suite_id':latest.suite_id,'passed':latest.passed,'synthetic':True,'run_id':latest.run_id}

@app.post('/api/knowledge/candidates/{candidate_id}/publish')
async def knowledge_candidate_publish(candidate_id:str,review_key:str=Header(default='',alias='X-BountyPilot-Review-Key')):
    _review_operator(review_key)
    try:publication=KnowledgePromotionService(store).publish_candidate(candidate_id)
    except PromotionError as exc:return {'ok':False,'error':str(exc)}
    return {'ok':True,'publication':publication.__dict__}

@app.post('/api/knowledge/publications/{publication_id}/revoke')
async def knowledge_publication_revoke(publication_id:str,body:dict,review_key:str=Header(default='',alias='X-BountyPilot-Review-Key')):
    reviewer=_review_operator(review_key)
    try:publication=KnowledgePromotionService(store).revoke_publication(publication_id,revoked_by=reviewer,reason=str(body.get('reason','')))
    except PromotionError as exc:return {'ok':False,'error':str(exc)}
    return {'ok':True,'publication':publication.__dict__}
@app.get('/api/missions/{mid}/memory')
async def mission_memory(mid:str,q:str='',limit:int=24,budget:int=12000):
    if not store.get_mission(mid): return {'error':'MISSION_NOT_FOUND'}
    eng=get_engine(mid)
    if not eng: return {'error':'MISSION_NOT_FOUND'}
    limit=max(1,min(int(limit),100)); budget=max(1000,min(int(budget),30000))
    query=q.strip() or str(store.getkv(mid,'mission_plan',{}))
    return {'memory':eng.master.memory.program_memory(mid,query=query,budget_chars=budget),'graph':eng.master.memory.graph(mid,limit=200),'stats':eng.master.memory.stats(mid),'query':query}

@app.get('/api/missions/{mid}/model-requests')
async def model_requests(mid:str,limit:int=200):
    if not store.get_mission(mid): return {'error':'MISSION_NOT_FOUND'}
    return {'requests':store.model_requests(mid,max(1,min(limit,500)))}

@app.get('/api/system/integrations')
async def integrations():return await integration_registry.health()
@app.get('/api/system/overview')
async def system_overview(mid:str=''):
    # Provider/integration discovery happens once. Tool catalog rendering is then
    # a cheap read of the discovered capability cache rather than another MCP round-trip.
    m,i=await asyncio.gather(model_gateway.health(),integration_registry.health())
    t,db,u=await asyncio.gather(tool_health(False),database_status(),model_usage(mid))
    return {'models':m,'integrations':i,'tools':t,'database':db,'usage':u,'memory':{'embedding':{'enabled':model_gateway.embedding_enabled,'model':model_gateway.embedding_model,'url':model_gateway.embedding_url or (model_gateway.local_url.rsplit('/chat/completions',1)[0]+'/embeddings'),**store.memory_embedding_overview()}},'version':__version__}

@app.get('/api/system/tools')
async def system_tools():
    return await tool_health(True)

async def tool_health(refresh=False):
    if refresh:
        await integration_registry.refresh_tools(force=True)
    catalog=ToolGateway(Scope('', '', ''),Policy(Scope('', '', ''),{}),store,integration_registry).catalog();return {'tools':catalog,'count':len(catalog),'kali_enabled':os.getenv('ENABLE_KALI_TOOLS','true').lower()=='true','full_terminal':os.getenv('ENABLE_FULL_TERMINAL','true').lower()=='true','auto_screenshots':os.getenv('AUTO_WEB_SCREENSHOTS','true').lower()=='true','mcp':{'burp':os.getenv('BURP_MCP_URL',''),'hexstrike':os.getenv('HEXSTRIKE_MCP_URL','')}}
@app.get('/api/system/status')
async def system_status():
    return {'product':'BountyPilot','version':__version__,'host':os.getenv('HOST','127.0.0.1'),'port':int(os.getenv('PORT','8787')),'db':store.path,'local_models':os.getenv('LOCAL_MODELS_ENABLED','true').lower()=='true','kali_tools':os.getenv('ENABLE_KALI_TOOLS','true').lower()=='true','reports_root':'data/reports/<run-id>/'}
@app.get('/api/programs')
async def programs(sidebar:int=0,current:str='',archived:int=0):
    out=[]
    executing={'BOOT','PREFLIGHT','SCOPE_VALIDATION','PLANNING','EXECUTING','EVIDENCE_PROCESSING','VERIFYING','REPLANNING','WAITING_FOR_MASTER','WAITING_FOR_OPERATOR'}
    # Default behavior for every existing v12 caller is unchanged: archived=0 excludes archived
    # programs, exactly as if the column didn't exist. archived=1 lists ONLY archived ones, for
    # the v13 Rules & Setup "Archived" section.
    source = store.archived_programs() if archived else store.programs()
    for p in source:
        d=dict(p); runs=store.program_runs(d['id']); active=next((r for r in runs if r['id']==d.get('active_run_id')), runs[0] if runs else None)
        cfg=json.loads(active['config'] or '{}') if active else json.loads(d.get('config') or '{}')
        pinned=bool(cfg.get('sidebar_pinned',False))
        active_state=str(active['state']) if active else str(d.get('state','ACTIVE'))
        if sidebar and not pinned and active_state not in executing and d['id'] != current:
            continue
        out.append({'id':d['id'],'name':d['name'],'goal':d.get('goal',''),'platform':d.get('platform','Generic'),'state':d.get('state','ACTIVE'),'created':d.get('created'),'updated':d.get('updated'),'active_run_id':d.get('active_run_id'),'run_count':len(runs),'active_run':dict(active) if active else None,'briefing':d.get('briefing',''),'config':cfg,'pinned':pinned,'archived_at':d.get('archived_at'),'archived':d.get('archived_at') is not None})
    return out

@app.get('/api/projects')
async def projects():
    # Compatibility alias: projects now represent persistent Programs.
    return await programs()

@app.post('/api/programs/bare')
async def create_program_bare(body:dict):
    """True program-only creation: no mission is created at all (not even BOOT), unlike
    POST /api/programs and POST /api/missions, both of which call eng.create() unconditionally
    (confirmed by reading their source — this was the one part of Finding 1 not yet closed by
    D2, since D2 only covers draft MISSION creation for a program that already exists).
    The existing routes are completely untouched; this is purely additive."""
    details=str(body.get('program_details','')).strip()
    if not details:return {'error':'PROGRAM_BRIEFING_REQUIRED'}
    parsed=parse_program(details)
    cfg={**parsed,**(body.get('config') or {})}
    for k in ['platform','program_url','rules','network_scope','code_scope','exclusions','rate_limit','forbidden_actions']:
        if body.get(k) not in (None,''):cfg[k]=body[k]
    explicit_target=str(body.get('target','')).strip()
    if explicit_target and not str(cfg.get('network_scope','')).strip() and not str(cfg.get('code_scope','')).strip():
        if explicit_target.startswith(('http://','https://')) and ('github.com/' not in explicit_target and 'gitlab.com/' not in explicit_target and 'bitbucket.org/' not in explicit_target): cfg['network_scope']=explicit_target
        elif explicit_target.startswith(('http://','https://')): cfg['code_scope']=explicit_target
        else: cfg['network_scope']=explicit_target
    name=str(body.get('name') or derive_program_name(details)).strip()
    goal=str(body.get('goal') or 'Authorized security assessment').strip()
    cfg['platform']=cfg.get('platform','Generic'); cfg['program_details']=details
    pid='prog-'+uuid.uuid4().hex[:12]
    revision=_new_scope_revision(pid,cfg,details,'initial_briefing')
    cfg['scope_revision_id']=revision.id; revision.config=dict(cfg)
    store.create_program(id=pid,name=name,goal=goal,platform=cfg['platform'],briefing=details,config=cfg,state='ACTIVE')
    store.save_scope_revision(revision)
    return {'ok':True,'program_id':pid,'parsed_scope':parsed.get('parser',{})}

@app.post('/api/programs')
async def create_program(body:dict):
    details=str(body.get('program_details','')).strip()
    if not details:return {'error':'PROGRAM_BRIEFING_REQUIRED'}
    parsed=parse_program(details)
    cfg={**parsed,**(body.get('config') or {})}
    for k in ['platform','program_url','rules','network_scope','code_scope','exclusions','rate_limit','forbidden_actions']:
        if body.get(k) not in (None,''):cfg[k]=body[k]
    explicit_target=str(body.get('target','')).strip()
    if explicit_target and not str(cfg.get('network_scope','')).strip() and not str(cfg.get('code_scope','')).strip():
        if explicit_target.startswith(('http://','https://')) and ('github.com/' not in explicit_target and 'gitlab.com/' not in explicit_target and 'bitbucket.org/' not in explicit_target): cfg['network_scope']=explicit_target
        elif explicit_target.startswith(('http://','https://')): cfg['code_scope']=explicit_target
        else: cfg['network_scope']=explicit_target
    name=str(body.get('name') or derive_program_name(details)).strip()
    goal=str(body.get('goal') or 'Authorized security assessment').strip()
    cfg['platform']=cfg.get('platform','Generic'); cfg['autopilot']=bool(body.get('autopilot',True)); cfg['program_details']=details
    pid='prog-'+uuid.uuid4().hex[:12]
    revision=_new_scope_revision(pid,cfg,details,'initial_briefing')
    cfg['scope_revision_id']=revision.id; revision.config=dict(cfg)
    store.create_program(id=pid,name=name,goal=goal,platform=cfg['platform'],briefing=details,config=cfg,state='ACTIVE')
    store.save_scope_revision(revision)
    _,_,eng=make_engine(cfg)
    mid=await eng.create(name,goal,cfg,program_id=pid); engines[mid]=eng
    await bus.emit(mid,'program.briefing_received',{'program_id':pid,'briefing_chars':len(details),'parser':parsed.get('parser',{}),'structured_fields':['network_scope','code_scope','exclusions','rate_limit','forbidden_actions']})
    event=await bus.emit(mid,'user.message',{'message':details,'kind':'program_briefing','program_id':pid})
    eng.master.memory.sync_operator_message(mid,details,event_id=event.get('seq'))
    if cfg.get('autopilot',True):asyncio.create_task(eng.run(mid))
    return {'id':pid,'program_id':pid,'run_id':mid,'parsed_scope':parsed.get('parser',{})}

@app.delete('/api/programs/{pid}')
async def delete_program(pid:str):
    ok,error=store.delete_program(pid)
    if not ok:
        return {'ok':False,'error':error}
    # Drop any in-memory engine reference after the authoritative DB removal.
    for rid in list(engines):
        try:
            mission=store.get_mission(rid)
            if mission and mission.get('program_id')==pid:
                engines.pop(rid,None)
        except Exception:
            pass
    return {'ok':True,'program_id':pid}

@app.post('/api/programs/{pid}/pin')
async def pin_program(pid:str,body:dict):
    p=store.get_program(pid)
    if not p:return {'ok':False,'error':'PROGRAM_NOT_FOUND'}
    cfg=json.loads(p['config'] or '{}');cfg['sidebar_pinned']=bool(body.get('pinned',True))
    store.update_program_config(pid,cfg)
    return {'ok':True,'id':pid,'pinned':cfg['sidebar_pinned']}

@app.post('/api/programs/{pid}/archive')
async def archive_program(pid:str):
    # Blocks while any mission under the program is non-terminal — same guard delete_program
    # already applies (store.py MISSION_STILL_ACTIVE), per the approved v13 archive policy.
    # Reversible: unlike DELETE, no row is removed; see restore_program below.
    ok,error=store.archive_program(pid)
    if not ok:return {'ok':False,'error':error}
    return {'ok':True,'id':pid,'archived':True}

@app.post('/api/programs/{pid}/restore')
async def restore_program(pid:str):
    ok,error=store.restore_program(pid)
    if not ok:return {'ok':False,'error':error}
    return {'ok':True,'id':pid,'archived':False}

@app.patch('/api/programs/{pid}')
async def patch_program(pid:str,body:dict):
    # Metadata only (name/platform/program_url). Scope/exclusions/rules/rate_limit/forbidden_actions
    # are deliberately NOT accepted here — those stay versioned via POST /api/programs/{pid}/revisions,
    # never overwritten in place, so scope history integrity is unaffected by this endpoint.
    for blocked in ('network_scope','code_scope','exclusions','rules','rate_limit','forbidden_actions'):
        if blocked in body:
            return {'ok':False,'error':'USE_REVISIONS_ENDPOINT_FOR_SCOPE_FIELDS','field':blocked}
    name=body.get('name'); platform=body.get('platform'); program_url=body.get('program_url')
    ok,error=store.update_program_metadata(pid,name=name,platform=platform,program_url=program_url)
    if not ok:return {'ok':False,'error':error}
    p=store.get_program(pid)
    return {'ok':True,'program':dict(p)}

@app.get('/api/programs/{pid}')
async def program(pid):
    p=store.get_program(pid)
    if not p:return {'error':'PROGRAM_NOT_FOUND'}
    runs=[dict(r) for r in store.program_runs(pid)]
    latest=store.latest_scope_revision(pid)
    return {'program':dict(p),'runs':runs,'scope_revision':dict(latest) if latest else None}

@app.post('/api/programs/{pid}/revisions')
async def revise_program(pid:str,body:dict):
    p=store.get_program(pid)
    if not p:return {'ok':False,'error':'PROGRAM_NOT_FOUND'}
    runs=store.program_runs(pid)
    latest_run=next((r for r in runs if r['id']==p['active_run_id']),runs[0] if runs else None)
    if latest_run and latest_run['state'] not in {'COMPLETED','FAILED','CANCELLED'}:
        return {'ok':False,'error':'MISSION_STILL_ACTIVE','active_run_id':latest_run['id'],'state':latest_run['state']}
    cfg=json.loads(p['config'] or '{}')
    fields=('network_scope','code_scope','exclusions','rules','rate_limit','forbidden_actions')
    for key in fields:
        if key in body:cfg[key]=str(body.get(key) or '')
    briefing=str(body.get('briefing',p['briefing'] or cfg.get('program_details','')) or '').strip()
    cfg['program_details']=briefing
    if body.get('reason') is not None:cfg['scope_change_reason']=str(body.get('reason') or '')
    revision=_persist_program_scope(pid,cfg,briefing,str(body.get('reason') or 'operator_scope_revision'))
    return {'ok':True,'program_id':pid,'revision_id':revision.id,'version':revision.version,'config':cfg}

@app.post('/api/programs/{pid}/run')
async def program_run(pid,body:dict=None):
    p=store.get_program(pid)
    if not p:return {'started':False,'error':'PROGRAM_NOT_FOUND'}
    active=store.get_mission(p['active_run_id']) if p['active_run_id'] else None
    active_engine=get_engine(active['id']) if active else None
    active_running=bool(active_engine and active_engine.is_running(active['id'])) if active else False
    # A BOOT mission created with autopilot=false is a draft/ready Mission, not
    # an active execution. It must not prevent the operator from creating another
    # Mission for the same Program. Running or operator-paused Missions remain bound
    # to the Program until explicitly completed/failed/stopped and reconciled.
    if active and active['state'] not in {'COMPLETED','FAILED','CANCELLED'} and not (active['state']=='BOOT' and not active_running):
        return {'started':False,'created':False,'program_id':pid,'run_id':active['id'],'state':active['state'],'error':'CURRENT_MISSION_NOT_TERMINAL'}
    body=body or {}
    cfg=json.loads(p['config'] or '{}')
    latest_revision=store.latest_scope_revision(pid)
    if latest_revision:cfg['scope_revision_id']=latest_revision['id']
    name=str(body.get('name') or p['name']).strip()
    goal=str(body.get('goal') or p['goal'] or 'Authorized security assessment').strip()
    cfg['autopilot']=bool(body.get('autopilot',cfg.get('autopilot',True)))
    _,_,eng=make_engine(cfg); mid=await eng.create(name,goal,cfg,program_id=pid); engines[mid]=eng
    if cfg['autopilot']:asyncio.create_task(eng.run(mid))
    return {'started':bool(cfg['autopilot']),'created':True,'program_id':pid,'run_id':mid,'resumed':False,'autopilot':cfg['autopilot']}

@app.get('/api/system/database')
async def database_status():
    return store.status()

@app.post('/api/missions')
async def create(body:dict):
    details=body.get('program_details','')
    parsed=parse_program(details) if details else {}
    cfg={**parsed,**(body.get('config') or {})}
    for k in ['platform','program_url','rules','network_scope','code_scope','exclusions','rate_limit','forbidden_actions']:
        if k in body and body[k] is not None and body[k]!='':cfg[k]=body[k]
    cfg.setdefault('platform',body.get('platform','Generic'));cfg.setdefault('rules','');cfg['autopilot']=body.get('autopilot',cfg.get('autopilot',True));cfg['program_details']=details or cfg.get('program_details','')
    name=body.get('name','Program'); goal=body.get('goal','Authorized security assessment'); pid='prog-'+uuid.uuid4().hex[:12]; revision=_new_scope_revision(pid,cfg,details,'initial_briefing'); cfg['scope_revision_id']=revision.id; revision.config=dict(cfg); store.create_program(id=pid,name=name,goal=goal,platform=cfg.get('platform','Generic'),briefing=details,config=cfg,state='ACTIVE'); store.save_scope_revision(revision); _,_,eng=make_engine(cfg);mid=await eng.create(name,goal,cfg,program_id=pid);engines[mid]=eng
    if details:
        await bus.emit(mid,'user.message',{'message':details,'kind':'mission_briefing'})
    if cfg.get('autopilot',True):asyncio.create_task(eng.run(mid))
    return {'id':mid,'parsed_scope':parsed.get('parser',{})}
@app.post('/api/missions/{mid}/autopilot')
async def mission_autopilot(mid:str, body:dict):
    m=store.get_mission(mid)
    if not m:return {'ok':False,'error':'MISSION_NOT_FOUND'}
    enabled=bool(body.get('enabled', False))
    if enabled and m['state'] in {'COMPLETED','FAILED','CANCELLED'}:
        return {'ok':False,'error':'MISSION_NOT_RESUMABLE','state':m['state']}
    cfg=json.loads(m['config'] or '{}')
    cfg['autopilot']=enabled
    store.update_mission_config(mid,cfg)
    await bus.emit(mid,'autopilot.setting_changed',{'enabled':enabled,'state':m['state'],'behavior':'finish_current_work_package_then_pause' if not enabled else 'continue_autonomous_cycles_when_running'})
    return {'ok':True,'mission_id':mid,'autopilot':enabled,'state':m['state'],'running':bool(get_engine(mid) and get_engine(mid).is_running(mid))}

@app.post('/api/missions/{mid}/run')
async def run(mid):
    eng=get_engine(mid)
    if not eng:return {'started':False,'error':'MISSION_NOT_FOUND'}
    m=store.get_mission(mid)
    if not m:return {'started':False,'error':'MISSION_NOT_FOUND'}
    if eng.is_running(mid):return {'started':False,'running':True,'state':m['state']}
    if m['state'] in {'COMPLETED','FAILED'}:
        return {'started':False,'running':False,'state':m['state'],'error':'RUN_NOT_RESUMABLE'}
    if m['state']=='CANCELLED' and not eng.restore_legacy_cancelled(mid):
        return {'started':False,'running':False,'state':m['state'],'error':'RUN_NOT_RESUMABLE'}
    if store.getkv(mid,'stop_requested',False):
        try:store.clear_stop_for_continue(mid)
        except ValueError as exc:return {'started':False,'running':False,'state':m['state'],'error':str(exc)}
    cfg=json.loads(m['config'] or '{}');cfg['autopilot']=True;store.update_mission_config(mid,cfg)
    await bus.emit(mid,'run.requested',{'reason':'operator_continue','state':m['state'],'autopilot':True})
    asyncio.create_task(eng.run(mid));return {'started':True,'running':True,'autopilot':True,'state':m['state']}
@app.post('/api/missions/{mid}/terminal')
async def terminal(mid,body:dict):
    eng=get_engine(mid)
    if not eng:return {'ok':False,'error':'MISSION_NOT_FOUND'}
    args={'command':str(body.get('command',''))}
    if body.get('target'):args['_bountypilot_target']=str(body.get('target'))
    return await eng.tools.call(mid,'terminal.exec',args)

@app.post('/api/missions/{mid}/authorization/resolve')
async def resolve_authorization(mid:str,body:dict):
    eng=get_engine(mid)
    if not eng:return {'ok':False,'error':'MISSION_NOT_FOUND'}
    decision_id=str(body.get('decision_id','')).strip(); action=str(body.get('action','')).strip().lower()
    decisions=store.getkv(mid,'authorization_decisions',[]) or []
    match=next((d for d in decisions if d.get('decision_id')==decision_id),None)
    if not match:
        match=next((d for d in _authorization_decisions(mid) if d.get('decision_id')==decision_id),None)
    if not match:return {'ok':False,'error':'AUTHORIZATION_DECISION_NOT_FOUND'}
    if match.get('status') not in {'rejected','requires_operator','pending_operator'}:return {'ok':False,'error':'DECISION_ALREADY_RESOLVED','status':match.get('status')}
    if action not in {'reject','authorize'}:return {'ok':False,'error':'INVALID_ACTION','allowed':['reject','authorize']}
    if action=='authorize':
        target=str(body.get('target') or match.get('target','')).strip(); kind=str(body.get('kind') or match.get('kind','host')).lower()
        if not target:return {'ok':False,'error':'TARGET_REQUIRED'}
        match['target']=target; match['kind']=kind
        mission=store.get_mission(mid); pid=mission['program_id'] if mission else None
        if not pid:return {'ok':False,'error':'PROGRAM_NOT_FOUND'}
        program=store.get_program(pid); cfg=json.loads(program['config'] or '{}') if program else {}
        mission_cfg=json.loads(mission['config'] or '{}')
        if kind in {'repo','repository','path','code'} or target.startswith(('git+','git@','ssh://','/','./','~/')):
            existing=str(cfg.get('code_scope','') or '').strip(); cfg['code_scope']='\n'.join(x for x in (existing,target) if x)
            mission_cfg['code_scope']=cfg['code_scope']
        else:
            existing=str(cfg.get('network_scope','') or '').strip(); cfg['network_scope']='\n'.join(x for x in (existing,target) if x)
            mission_cfg['network_scope']=cfg['network_scope']
        briefing=str(program['briefing'] or cfg.get('program_details','') or '') if program else str(cfg.get('program_details','') or '')
        revision=_persist_program_scope(pid,cfg,briefing,'operator_authorized_scope_amendment')
        mission_cfg['scope_revision_id']=revision.id
        store.update_mission_config(mid,mission_cfg)
        from .scope import Scope
        eng.policy.scope=Scope(mission_cfg.get('network_scope',''),mission_cfg.get('code_scope',''),mission_cfg.get('exclusions',''))
        match['status']='operator_authorized'; match['reason']='OPERATOR_SCOPE_AMENDMENT'; match['operator_action']='authorize'; match['resolved_at']=time.time()
        amendments=store.getkv(mid,'authorization_amendments',[]) or []; amendments.append({'decision_id':decision_id,'target':target,'kind':kind,'scope_revision_id':revision.id,'reason':'Operator explicitly amended the authorization boundary.'}); store.setkv(mid,'authorization_amendments',amendments[-50:])
    else:
        match['status']='operator_rejected'; match['reason']='OPERATOR_REJECTED'; match['operator_action']='reject'; match['resolved_at']=time.time()
    store.setkv(mid,'authorization_decisions',decisions[-100:])
    try:
        from .domain import AuthorizationRecord
        rows = store.authorization_records(mid)
        row = next((r for r in rows if r['id']==decision_id), None)
        if row:
            rec = AuthorizationRecord(row['program_id'], row['mission_id'], row['action'], row['target'], 'operator_authorized' if action=='authorize' else 'operator_rejected', match.get('reason',''), proposal_id=row['proposal_id'] or '', basis=row['basis'] or '', id=row['id'], created_at=row['created'], resolved_at=time.time())
            store.update_authorization_record(rec)
    except Exception:
        pass
    feedback=store.getkv(mid,'authorization_feedback',[]) or []
    feedback.append({'cycle':match.get('cycle',0),'proposal_id':match.get('proposal_id',''),'status':match['status'],'kind':match.get('kind',''),'title':match.get('title',''),'target':match.get('target',''),'reason':match['reason'],'instruction':'Do not repeat unchanged.' if action=='reject' else 'Operator amended authorization; re-plan against the updated boundary.'})
    store.setkv(mid,'authorization_feedback',feedback[-50:])
    await bus.emit(mid,'authorization.resolved',{'decision_id':decision_id,'action':action,'status':match['status'],'target':match.get('target',''),'reason':match['reason'],'continued':False})
    return {'ok':True,'decision':match,'resumed':False,'continue_required':True}

@app.post('/api/missions/{mid}/cancel')
async def cancel(mid):
    eng=get_engine(mid)
    if not eng:return {'cancelled':False,'error':'MISSION_NOT_FOUND'}
    eng.cancel_mission(mid);return {'cancelled':True}
@app.get('/api/missions/{mid}/attention')
async def mission_attention(mid:str):
    """D1: a read-model aggregator over data that already exists. Does NOT replace
    /authorization/resolve or /tool-install/resolve — those are untouched; resolving
    through them is exactly what makes an item disappear from this list on the next read."""
    m=store.get_mission(mid)
    if not m:return {'error':'MISSION_NOT_FOUND'}
    items=[]
    for d in _authorization_decisions(mid):
        if d.get('status')=='requires_operator':
            items.append({'id':d['decision_id'],'type':'authorization','status':'open',
                          'created_ts':d.get('created_at'),'related_wp_id':None,
                          'related_request_id':d.get('proposal_id'),
                          'reason':d.get('reason') or f"{d.get('kind','')} on {d.get('target','')}".strip(),
                          'payload':d,'allowed_actions':['authorize','reject']})
    for t in (store.getkv(mid,'tool_install_requests',[]) or []):
        if t.get('status')=='pending':
            items.append({'id':t['request_id'],'type':'tool_install','status':'open',
                          'created_ts':t.get('created'),'related_wp_id':None,'related_request_id':None,
                          'reason':f"{t.get('missing_binary','a tool')} not found on Kali host",
                          'payload':t,'allowed_actions':['approve','reject']})
    items.sort(key=lambda x: x.get('created_ts') or 0)
    return {'mission_id':mid,'items':items,'count':len(items)}

@app.get('/api/missions/{mid}/findings/page')
async def mission_findings_page(mid:str,after:int=0,limit:int=200):
    m=store.get_mission(mid)
    if not m:return {'error':'MISSION_NOT_FOUND'}
    rows=store.db.execute('SELECT rowid,* FROM findings WHERE mission=? AND rowid>? ORDER BY rowid LIMIT ?',
                           (mid,after,max(1,min(int(limit),1000)))).fetchall()
    # id (the real, stable row identity) must come first so a JSON blob can never shadow it with
    # an unrelated field of the same name — confirmed as a real bug: the previous version spread
    # only json.loads(r['data']) after seq, so a finding/evidence row's actual id column was
    # never exposed at all, breaking any id-based lookup or finding-to-evidence linking.
    out=[{**json.loads(r['data']),'seq':r['rowid'],'id':r['id']} for r in rows]
    return {'mission_id':mid,'items':out,'next_after':out[-1]['seq'] if out else after,'returned':len(out)}

@app.get('/api/missions/{mid}/evidence/page')
async def mission_evidence_page(mid:str,after:int=0,limit:int=200):
    m=store.get_mission(mid)
    if not m:return {'error':'MISSION_NOT_FOUND'}
    rows=store.db.execute('SELECT rowid,* FROM evidence WHERE mission=? AND rowid>? ORDER BY rowid LIMIT ?',
                           (mid,after,max(1,min(int(limit),1000)))).fetchall()
    def redact_evidence_item(item):
        # Evidence storage itself is deliberately kept unredacted (see app/tools.py:
        # 'retained in program-scoped execution evidence' — a bug bounty report needs the
        # real HTTP response/token as proof). The interactive browsing endpoint below
        # redacts string fields by default instead; GET .../unredacted (below) is the
        # explicit, separately-callable reveal path, mirroring the existing
        # model-requests/{id}-style pattern rather than inventing a new one.
        out={}
        for k,v in item.items():
            if isinstance(v,str):
                safe,_=redact_value(v,key=k); out[k]=safe
            else:
                out[k]=v
        return out
    out=[redact_evidence_item({**json.loads(r['data']),'seq':r['rowid'],'id':r['id']}) for r in rows]
    return {'mission_id':mid,'items':out,'next_after':out[-1]['seq'] if out else after,'returned':len(out)}

@app.get('/api/missions/{mid}/evidence/{eid}/unredacted')
async def mission_evidence_unredacted(mid:str,eid:str):
    """Explicit, separately-logged reveal of one evidence item's full, unredacted content.
    Not called by default anywhere in the UI; exists for the operator's deliberate 'Reveal'
    action, matching blueprint section 13.5's reveal-action design rather than a silent toggle
    on data already redacted in the browser."""
    m=store.get_mission(mid)
    if not m:return {'error':'MISSION_NOT_FOUND'}
    row=store.db.execute('SELECT rowid,* FROM evidence WHERE mission=? AND id=?',(mid,eid)).fetchone()
    if not row:return {'error':'EVIDENCE_NOT_FOUND'}
    await bus.emit(mid,'evidence.unredacted_reveal',{'evidence_id':eid})
    return {**json.loads(row['data']),'seq':row['rowid'],'id':row['id']}

@app.get('/api/missions/{mid}/now')
async def mission_now(mid:str):
    """D6: a pure read model folding existing events + mission row. Writes nothing."""
    m=store.get_mission(mid)
    if not m:return {'error':'MISSION_NOT_FOUND'}
    event_info=store.event_window(mid,after=0,limit=50)
    rows=event_info['events']
    active=None; last_completed=None
    for x in reversed(rows):
        t=x['type']
        if active is None and t in ('master.started','master.decision','worker.started','tool.start'):
            active={'kind':t,'seq':x['id'],'ts':x['ts'],'data':json.loads(x['data'])}
        if last_completed is None and t in ('work_package.completed','mission.completed','tool.finish'):
            last_completed={'kind':t,'seq':x['id'],'ts':x['ts'],'data':json.loads(x['data'])}
        if active and last_completed:break
    eng=get_engine(mid)
    freshness='unknown' if not rows else ('live' if eng and eng.is_running(mid) else 'stale')
    wait_reason=store.getkv(mid,'wait_reason',None)
    return {'mission_id':mid,'as_of_seq':event_info['latest_seq'],'mission_state':m['state'],
            'cycle':store.getkv(mid,'cycle',0) or 0,'active':active,'last_completed':last_completed,
            'freshness':freshness,'wait_reason':wait_reason,
            'is_clean_pause':wait_reason=='AUTOPILOT_DISABLED'}

@app.get('/api/ui/contract')
async def ui_contract():
    return {'version':'1.0.0'}

@app.get('/api/missions/{mid}/assurance')
async def mission_assurance(mid:str):
    m=store.get_mission(mid)
    if not m:return {'ok':False,'error':'MISSION_NOT_FOUND'}
    return {'program_id':m['program_id'],'mission_id':mid,'authorization_records':[dict(x) for x in store.authorization_records(mid)],'execution_grants':[dict(x) for x in store.execution_grants(mid)],'execution_attempts':[dict(x) for x in store.execution_attempts(mid)],'investigations':[dict(x) for x in store.investigations(mid)],'coverage_items':[dict(x) for x in store.coverage_items(mid)],'observations':[dict(x) for x in store.observations(mid)],'assertions':[dict(x) for x in store.assertions(mid)],'verification_records':[dict(x) for x in store.verification_records(mid)],'decisions':[dict(x) for x in store.decision_records(mid)]}

@app.get('/api/missions')
async def missions():return [dict(x) for x in store.missions()]
@app.get('/api/missions/{mid}')
async def mission(mid,event_limit:int=500):
    m=store.get_mission(mid)
    if not m:return {'error':'MISSION_NOT_FOUND'}
    eng=get_engine(mid); legacy_resumable=eng.legacy_cancelled_resumable(mid) if eng else False
    event_info=store.event_window(mid,after=0,limit=max(1,min(int(event_limit),5000)))
    event_rows=[{'seq':x['id'],'type':x['type'],'data':json.loads(x['data']),'ts':x['ts']} for x in event_info['events']]
    mission_plan=store.getkv(mid,'mission_plan',{}) or {}
    work_packages=_backfill_work_packages_from_events(mid,event_rows,mission_plan)
    return {'mission':dict(m),'program':dict(store.get_program(m['program_id'])) if m['program_id'] and store.get_program(m['program_id']) else None,'config':json.loads(m['config'] or '{}'),'cycle':store.getkv(mid,'cycle',0) or 0,'mission_plan':mission_plan,'legacy_resumable':legacy_resumable,'lifecycle':_mission_lifecycle(mid,m),'tasks':[json.loads(x['data']) for x in store.tasks(mid)],'findings':[json.loads(x['data']) for x in store.findings(mid)],'evidence':[json.loads(x['data']) for x in store.evidence(mid)],'events':event_rows,'event_total':event_info['event_total'],'oldest_seq':event_info['oldest_seq'],'latest_seq':event_info['latest_seq'],'events_truncated':event_info['truncated'],'work_packages':work_packages,'contexts':store.context_bundles(mid),'authorization_decisions':_authorization_decisions(mid),'authorization_feedback':store.getkv(mid,'authorization_feedback',[]) or [],'tool_install_requests':store.getkv(mid,'tool_install_requests',[]) or [],'program_definition':store.getkv(mid,'program_definition',{}) or {}}

@app.get('/api/missions/{mid}/contexts')
async def mission_contexts(mid:str,limit:int=30):
    if not store.get_mission(mid):return {'error':'MISSION_NOT_FOUND'}
    return {'contexts':store.context_bundles(mid,max(1,min(int(limit),200)))}

@app.get('/api/missions/{mid}/contexts/{context_id}')
async def mission_context(mid:str,context_id:str):
    if not store.get_mission(mid):return {'error':'MISSION_NOT_FOUND'}
    context=store.context_bundle(mid,context_id)
    return context if context else {'error':'CONTEXT_NOT_FOUND'}
@app.post('/api/missions/{mid}/chat')
async def mission_chat(mid:str,body:dict):
    eng=get_engine(mid)
    if not eng:return {'ok':False,'error':'MISSION_NOT_FOUND'}
    msg=str(body.get('message','')).strip()
    if not msg:return {'ok':False,'error':'EMPTY_MESSAGE'}
    event=await bus.emit(mid,'user.message',{'message':msg})
    store.setkv(mid,'operator_hint',msg)
    eng.master.memory.sync_operator_message(mid,msg,event_id=event.get('seq'))
    m=store.get_mission(mid)
    restored=False
    if m and m['state']=='CANCELLED':
        restored=eng.restore_legacy_cancelled(mid)
        m=store.get_mission(mid)
    # Chat is an operator communication channel, not an implicit resume control.
    # A durable STOP or operator-review wait must remain explicit until Continue is
    # pressed or an authorization/tool-install workflow explicitly resumes it.
    if m and m['state'] not in {'FAILED','CANCELLED','WAITING_FOR_OPERATOR'} and not store.getkv(mid,'stop_requested',False):
        asyncio.create_task(eng.run(mid))
    return {'ok':True,'resumed':bool(restored or (m and m['state'] not in {'FAILED','CANCELLED'}))}

@app.get('/api/missions/{mid}/events')
async def events(mid,after:int=0,limit:int=500,types:str=''):
    if not store.get_mission(mid):return {'error':'MISSION_NOT_FOUND'}
    page=store.event_window(mid,after=after,limit=max(1,min(int(limit),5000)))
    page['events']=[{'seq':x['id'],'type':x['type'],'data':json.loads(x['data']),'ts':x['ts']} for x in page['events']]
    if types:
        wanted={t.strip() for t in types.split(',') if t.strip()}
        page['events']=[e for e in page['events'] if e['type'] in wanted]
    return page

@app.post('/api/missions/{mid}/tool-install/resolve')
async def resolve_tool_install(mid:str,body:dict):
    eng=get_engine(mid)
    if not eng:return {'ok':False,'error':'MISSION_NOT_FOUND'}
    request_id=str(body.get('request_id','')).strip();action=str(body.get('action','')).strip().lower()
    result=await eng.tools.resolve_install(mid,request_id,action)
    if result.get('ok') and result.get('request',{}).get('status')=='installed':
        m=store.get_mission(mid)
        if m and m['state']=='WAITING_FOR_OPERATOR':
            asyncio.create_task(eng.run(mid));result['resumed']=True
    return result
@app.get('/api/missions/{mid}/evidence/{eid}/file')
async def evidence_file(mid,eid):
    for row in store.evidence(mid):
        obj=json.loads(row['data'])
        if obj.get('id')==eid and obj.get('kind')=='screenshot':
            p=Path(obj.get('content',''))
            if p.exists(): return FileResponse(p,media_type='image/png',filename=p.name)
    return PlainTextResponse('EVIDENCE_FILE_NOT_FOUND',status_code=404)
@app.get('/api/missions/{mid}/report')
async def report(mid):
    eng=get_engine(mid)
    if not eng:return PlainTextResponse('MISSION_NOT_FOUND',status_code=404)
    return PlainTextResponse(eng.report(mid),media_type='text/markdown')
@app.get('/api/missions/{mid}/report/download')
async def report_download(mid):
    eng=get_engine(mid)
    if not eng:return PlainTextResponse('MISSION_NOT_FOUND',status_code=404)
    path=eng.write_reports(mid)/'report.md';return FileResponse(path,media_type='text/markdown',filename=f'{mid}-report.md')
@app.get('/api/missions/{mid}/report/json')
async def report_json(mid):
    eng=get_engine(mid)
    if not eng:return PlainTextResponse('MISSION_NOT_FOUND',status_code=404)
    return eng.report_json(mid)
@app.get('/api/missions/{mid}/report/files')
async def report_files(mid):
    eng=get_engine(mid)
    if not eng:return PlainTextResponse('MISSION_NOT_FOUND',status_code=404)
    root=eng.write_reports(mid)
    return {'root':str(root),'markdown':f'/api/missions/{mid}/report','markdown_download':f'/api/missions/{mid}/report/download','html':f'/api/missions/{mid}/report/html','json':f'/api/missions/{mid}/report/json'}
@app.get('/api/missions/{mid}/report/html')
async def report_html(mid):
    eng=get_engine(mid)
    if not eng:return HTMLResponse('MISSION_NOT_FOUND',status_code=404)
    path=eng.write_reports(mid)/'report.html';return FileResponse(path,media_type='text/html',filename=f'{mid}-report.html')
@app.websocket('/ws/{mid}')
async def ws(w:WebSocket,mid:str):
    await w.accept();last=int(w.query_params.get('after','0'))
    # Subscribe before replaying history. Otherwise an event emitted between the
    # history query and subscribe is invisible to this socket until a full reload.
    q=bus.subscribe(mid)
    try:
        # Explicit connection acknowledgement lets the UI distinguish a genuinely
        # live stream from a rendered history snapshot. It is deliberately not
        # persisted as an execution event.
        await w.send_json({'seq':0,'type':'stream.connected','data':{'after':last,'mission_id':mid},'ts':time.time()})
        history=store.event_window(mid,after=last,limit=500)
        for x in history['events']:
            await w.send_json({'seq':x['id'],'type':x['type'],'data':json.loads(x['data']),'ts':x['ts']})
        if history['truncated'] or history['has_more']:
            await w.send_json({'seq':0,'type':'stream.resync_required','data':{'reason':'history_page_limit','after':history['next_after'],'oldest_seq':history['oldest_seq'],'latest_seq':history['latest_seq'],'has_more':history['has_more']},'ts':time.time()})
        while True:
            try:
                msg=await asyncio.wait_for(q.get(),timeout=15)
                await w.send_json(msg)
            except asyncio.TimeoutError:
                await w.send_json({'seq':0,'type':'stream.heartbeat','data':{'ts':time.time()},'ts':time.time()})
    except Exception:
        bus.unsubscribe(mid,q)
if __name__=='__main__':
    import uvicorn;uvicorn.run('app.__main__:app',host=os.getenv('HOST','127.0.0.1'),port=int(os.getenv('PORT','8787')))
