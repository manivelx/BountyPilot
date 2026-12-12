import asyncio, hashlib, json, re, time, uuid, html, os
from pathlib import Path
from .models import State,Task,Evidence,Finding
from .orchestrator import MasterOrchestrator, TOOL_FOR_KIND
from .domain import Assertion, VerificationRecord, DecisionRecord

class Engine:
    def _master_provider(self):
        resolver=getattr(self.model,'master_provider',None)
        if callable(resolver):
            return resolver()
        return str(getattr(self.model,'last_provider',{}).get('master','router'))
    def __init__(self,store,bus,policy,tools,model):
        self.s=store; self.bus=bus; self.policy=policy; self.tools=tools; self.model=model
        self.master=MasterOrchestrator(store,bus,policy,tools,model)
        self.running=set(); self.cancel=set(); self.stop_requested=set()
        self.run_tasks={}
    async def create(self,name,goal,config,program_id=None):
        mid=uuid.uuid4().hex[:12]
        self.s.mission(id=mid,name=name,goal=goal,scope=config.get('network_scope',''),config=config,state=State.BOOT.value,program_id=program_id)
        # The original briefing is immutable mission/program context. Persist it before
        # the first Model Router planning request; the first request then receives the
        # complete original text from the stored Program record.
        briefing=str(config.get('program_details','') or '')
        if briefing:
            self.master.memory.sync_briefing(mid,briefing,program_id=program_id)
            self.s.setkv(mid,'original_briefing_sha256',hashlib.sha256(briefing.encode()).hexdigest())
            self.s.setkv(mid,'original_briefing_persisted',True)
        safe_config=json.dumps(config or {},sort_keys=True,ensure_ascii=False,default=str)
        await self.bus.emit(mid,'mission.created',{'mission_id':mid,'program_id':program_id,'config_sha256':hashlib.sha256(safe_config.encode()).hexdigest(),'goal_sha256':hashlib.sha256(str(goal or '').encode()).hexdigest(),'original_briefing_persisted':bool(briefing)})
        if program_id:
            self.s.update_program_run(program_id,mid,'ACTIVE')
            await self.bus.emit(mid,'run.created',{'program_id':program_id,'run_id':mid})
        return mid
    def _master_session_id(self, mid):
        m=self.s.get_mission(mid)
        pid=(m['program_id'] if m and 'program_id' in m.keys() else None) or mid
        scope=os.getenv('MODEL_ROUTER_SESSION_SCOPE','program').strip().lower()
        return f"bp-master-{pid if scope=='program' else mid}"

    def is_running(self,mid):
        return mid in self.running
    def _stop_requested(self,mid):
        return bool(self.s.getkv(mid,'stop_requested',False))
    def _check_stop(self,mid):
        if self._stop_requested(mid):raise RuntimeError('MANUAL_STOP')
    def _acknowledge_stop(self,mid):
        outstanding=any(row['status'] in {'unknown','started'} for row in self.s.execution_attempts(mid))
        status='outcome_unknown' if outstanding else 'stopped'
        self.s.acknowledge_stop(mid,status)
        self.s.setkv(mid,'wait_reason','EXECUTION_OUTCOME_UNKNOWN' if outstanding else 'MANUAL_STOP')
        return status
    async def state(self,mid,s):
        if s!=State.WAITING_FOR_OPERATOR and self._stop_requested(mid):raise RuntimeError('MANUAL_STOP')
        self.s.update_state(mid,s.value); m=self.s.get_mission(mid);
        if m and m['program_id']:
            self.s.update_program_run(m['program_id'],mid,'ACTIVE' if s.value not in {State.COMPLETED.value,State.CANCELLED.value,State.FAILED.value} else s.value)
        await self.bus.emit(mid,'state.changed',{'state':s.value})
    async def run(self,mid):
        if mid in self.running:return
        if self._stop_requested(mid):
            self._acknowledge_stop(mid)
            self.s.update_state(mid,State.WAITING_FOR_OPERATOR.value)
            return
        if any(row['status']=='unknown' for row in self.s.execution_attempts(mid)):
            self.s.update_state(mid,State.WAITING_FOR_OPERATOR.value);self.s.setkv(mid,'wait_reason','EXECUTION_OUTCOME_UNKNOWN');return
        self.running.add(mid); self.run_tasks[mid]=asyncio.current_task(); self.model.clear_cancel(mid); m=self.s.get_mission(mid)
        if not m:self.running.discard(mid);return
        cfg=json.loads(m['config']) if m['config'] else {}
        try:
            await self.state(mid,State.PREFLIGHT)
            if getattr(self.tools,'integrations',None) is not None:
                self._check_stop(mid)
                external=await self.tools.integrations.refresh_tools(force=True)
                self._check_stop(mid)
                self.master.sync_tool_knowledge()
                await self.bus.emit(mid,'integrations.ready',{'burp_tools':len(external.get('burp_mcp',[])),'hexstrike_tools':len(external.get('hexstrike_mcp',[]))})
            await self.bus.emit(mid,'autopilot.started',{'mode':'master-worker-loop','master':self._master_provider(),'worker':'local-qwen','stopping_conditions':['master declares sufficient authorized coverage','policy boundary','manual stop','fatal infrastructure error']})
            if not self.model.inference_verified(self._master_provider()):
                await self.state(mid,State.WAITING_FOR_MASTER)
                await self.bus.emit(mid,'master.unavailable',{'cycle':0,'reason':'MASTER_INFERENCE_NOT_VERIFIED','action':'Run Test Master inference before starting the assessment.'})
                return
            if not self.model.local_enabled or not self.model.inference_verified('local'):
                await self.state(mid,State.WAITING_FOR_MASTER)
                await self.bus.emit(mid,'worker.blocked',{'cycle':0,'reason':'QWEN_INFERENCE_NOT_VERIFIED','action':'Run Test Qwen inference before starting the assessment.'})
                return
            await self.state(mid,State.SCOPE_VALIDATION)
            if not self.policy.scope.hosts and not self.policy.scope.urls and not self.policy.scope.repo_urls and not self.policy.scope.paths: raise RuntimeError('NO_EXPLICIT_AUTHORIZED_SCOPE')
            await self.bus.emit(mid,'scope.validated',self.policy.scope.summary())
            cycle=int(self.s.getkv(mid,'cycle',0) or 0)
            while True:
                self._check_stop(mid)
                if mid in self.cancel:raise RuntimeError('CANCELLED')
                # Autopilot can be disabled from the global operator header. The
                # current bounded Work Package is allowed to finish; the next cycle
                # pauses with state/evidence persisted. STOP remains the immediate
                # cancellation control.
                latest = self.s.get_mission(mid)
                latest_cfg = json.loads(latest['config'] or '{}') if latest and latest['config'] else {}
                if not latest_cfg.get('autopilot', True):
                    await self.state(mid, State.WAITING_FOR_OPERATOR)
                    self.s.setkv(mid, 'wait_reason', 'AUTOPILOT_DISABLED')
                    await self.bus.emit(mid, 'autopilot.paused', {'reason':'AUTOPILOT_DISABLED','cycle':cycle,'message':'Autopilot is off. The previous Work Package and its evidence are preserved; enable Autopilot and press Continue to resume.'})
                    return
                cycle+=1; self.s.setkv(mid,'cycle',cycle); await self.state(mid,State.PLANNING)
                self._check_stop(mid)
                decision=await self.master.decide(mid,cycle)
                self._check_stop(mid)
                if decision.reason=='MASTER_UNAVAILABLE':
                    await self.state(mid,State.WAITING_FOR_MASTER)
                    await self.bus.emit(mid,'autopilot.stopped',{'reason':'MASTER_UNAVAILABLE','cycle':cycle}); return
                if decision.reason in {'MASTER_PLAN_REQUIRES_OPERATOR','MASTER_PLAN_REJECTED_BY_AUTHORIZATION','MASTER_PLAN_REPEATED_AUTHORIZATION_REJECTION'}:
                    await self.state(mid,State.WAITING_FOR_OPERATOR)
                    await self.bus.emit(mid,'autopilot.awaiting_operator',{'cycle':cycle,'reason':'AUTHORIZATION_OPERATOR_REVIEW','message':'BountyPilot could not prove one or more proposed actions are inside the current authorization boundary. Review and resolve the authorization request; no unresolved work was executed.','decisions':self.s.getkv(mid,'authorization_decisions',[]) or []})
                    return
                pending_rows=[r for r in self.s.tasks(mid) if json.loads(r['data']).get('status')=='queued']
                if not decision.tasks and pending_rows:
                    await self.bus.emit(mid,'task.queue_resumed',{'cycle':cycle,'count':len(pending_rows),'reason':'MASTER_LEFT_AUTHORIZED_QUEUED_WORK'})
                    queued_specs=[]
                    for row in pending_rows:
                        obj=json.loads(row['data'])
                        meta=obj.get('result_summary',{}) if isinstance(obj.get('result_summary',{}),dict) else {}
                        allowed=meta.get('preferred_tools',meta.get('allowed_tools',[]))
                        queued_specs.append({'id':obj['id'],'kind':obj['kind'],'title':obj['title'],'target':obj.get('target',''),'priority':obj.get('priority',50),'objective':meta.get('objective',''),'preferred_tools':allowed,'args':meta.get('master_args',{}),'verification':meta.get('verification',''),'worker_instructions':meta.get('worker_instructions',''),'sequence':meta.get('sequence',len(queued_specs)+1),'stop_conditions':meta.get('stop_conditions',[]),'decision_points':meta.get('decision_points',[])})
                    self._check_stop(mid)
                    executed,worker_meta=await self.master.worker_execute_batch(mid,queued_specs,cycle)
                    rows={json.loads(r['data']).get('id'):r for r in self.s.tasks(mid)}
                    executed_ids=set()
                    for item in executed:
                        executed_ids.add(item['task_id']); trow=rows.get(item['task_id'])
                        if not trow: continue
                        t=self.task_obj(json.loads(trow['data'])); t.status='done' if item['ok'] else 'failed'; t.result_summary={**t.result_summary,'worker_tool':item['tool'],'worker_result_summary':item['summary']}; t.updated_at=time.time(); self.s.save_task(mid,t); await self.bus.emit(mid,'task.completed',{'task_id':t.id,'cycle':cycle,'title':t.title,'kind':t.kind,'target':t.target,'status':t.status,'ok':item['ok'],'tool':item['tool'],'summary':item['summary']})
                        if item.get('raw'):
                            await self.capture_execution_evidence(mid,t,item)
                    for spec in queued_specs:
                        if spec['id'] not in executed_ids:
                            trow=rows.get(spec['id'])
                            if trow:
                                t=self.task_obj(json.loads(trow['data'])); t.status='queued' if worker_meta.get('status')=='decision_required' else 'failed'; t.updated_at=time.time(); self.s.save_task(mid,t)
                    self._check_stop(mid)
                    if worker_meta.get('authorization_required') or worker_meta.get('outcome_unknown'):
                        await self.state(mid,State.WAITING_FOR_OPERATOR);self.s.setkv(mid,'wait_reason','EXECUTION_OUTCOME_UNKNOWN' if worker_meta.get('outcome_unknown') else 'AUTHORIZATION_OPERATOR_REVIEW');return
                    if worker_meta.get('status')=='decision_required':
                        await self.bus.emit(mid,'worker.decision_required',{'cycle':cycle,'message':worker_meta.get('decision_required',''),'task_count':len(queued_specs)})
                    await self.bus.emit(mid,'work_package.completed',{'cycle':cycle,'work_package_id':f'wp-{cycle}','task_count':len(queued_specs),'tool_calls':len(executed),'status':worker_meta.get('status','completed'),'suggestions':len(worker_meta.get('suggestions_for_master',[]) or []),'decision_required':worker_meta.get('decision_required','')})
                    self._check_stop(mid);await self.state(mid,State.EVIDENCE_PROCESSING); await self.analyze(mid,cfg,cycle); self._check_stop(mid);await self.state(mid,State.VERIFYING); await self.verify_findings(mid,cfg)
                    await self.bus.emit(mid,'cycle.completed',{'cycle':cycle,'tasks':len(queued_specs),'evidence':len(self.s.evidence(mid)),'findings':len(self.s.findings(mid)),'source':'queued-work'})
                    if self.verified_findings(mid):
                        await self.bus.emit(mid,'autopilot.stopped',{'reason':'VERIFIED_FINDING','cycle':cycle}); break
                    continue
                if not decision.tasks:
                    # A Master completion recommendation is never an automatic
                    # mission termination. Give the Master one explicit completion
                    # challenge based on the original briefing and accumulated state.
                    await self.state(mid,State.REPLANNING)
                    await self.bus.emit(mid,'master.completion_proposed',{'cycle':cycle,'reason':decision.reason or 'MASTER_PROPOSED_COMPLETION','action':'Re-check the original briefing, plan and coverage before stopping.'})
                    self._check_stop(mid)
                    challenged=await self.master.decide(mid,cycle,completion_challenge=True)
                    self._check_stop(mid)
                    if challenged.tasks:
                        decision=challenged
                    else:
                        await self.state(mid,State.WAITING_FOR_OPERATOR)
                        await self.bus.emit(mid,'autopilot.awaiting_operator',{'cycle':cycle,'reason':'MASTER_HAS_NO_JUSTIFIED_NEXT_OBJECTIVE','message':'Master could not produce another bounded authorized objective. Continue to request another planning pass or Stop to finish and save the mission.'})
                        return
                if not decision.tasks:
                    continue
                self._check_stop(mid)
                if mid in self.cancel:raise RuntimeError('CANCELLED')
                worker_tasks=[]
                for spec in decision.tasks:
                    t=Task(spec['kind'],spec['title'],spec['target'],spec['priority']); t.provider='worker'; t.result_summary={'objective':spec.get('objective',''),'preferred_tools':spec.get('preferred_tools',spec.get('allowed_tools',[])),'verification':spec.get('verification',''),'worker_instructions':spec.get('worker_instructions',''),'sequence':spec.get('sequence',len(worker_tasks)+1),'stop_conditions':spec.get('stop_conditions',[]),'decision_points':spec.get('decision_points',[]),'cycle':cycle,'master_assigned':True,'master_args':spec.get('args',{})}
                    self.s.save_task(mid,t); worker_tasks.append({'id':t.id,**spec})
                    await self.bus.emit(mid,'task.assigned',{'task_id':t.id,'cycle':cycle,'kind':t.kind,'title':t.title,'target':t.target,'objective':spec.get('objective',''),'verification':spec.get('verification',''),'worker_instructions':spec.get('worker_instructions',''),'sequence':spec.get('sequence',len(worker_tasks))})
                self._check_stop(mid)
                executed,worker_meta=await self.master.worker_execute_batch(mid,worker_tasks,cycle)
                executed_ids=set()
                rows={json.loads(r['data']).get('id'):r for r in self.s.tasks(mid)}
                for item in executed:
                    executed_ids.add(item['task_id']); trow=rows.get(item['task_id'])
                    if not trow: continue
                    t=self.task_obj(json.loads(trow['data'])); t.status='done' if item['ok'] else 'failed'; t.result_summary={**t.result_summary,'worker_tool':item['tool'],'worker_result_summary':item['summary']}; t.updated_at=time.time(); self.s.save_task(mid,t); await self.bus.emit(mid,'task.completed',{'task_id':t.id,'cycle':cycle,'title':t.title,'kind':t.kind,'target':t.target,'status':t.status,'ok':item['ok'],'tool':item['tool'],'summary':item['summary']})
                    if item.get('raw'):
                        await self.capture_execution_evidence(mid,t,item)
                for spec in worker_tasks:
                    if spec['id'] not in executed_ids:
                        trow=rows.get(spec['id'])
                        if trow:
                            t=self.task_obj(json.loads(trow['data'])); t.status='queued' if worker_meta.get('status')=='decision_required' else 'failed'; t.updated_at=time.time(); self.s.save_task(mid,t)
                self._check_stop(mid)
                if worker_meta.get('authorization_required') or worker_meta.get('outcome_unknown'):
                    await self.state(mid,State.WAITING_FOR_OPERATOR);self.s.setkv(mid,'wait_reason','EXECUTION_OUTCOME_UNKNOWN' if worker_meta.get('outcome_unknown') else 'AUTHORIZATION_OPERATOR_REVIEW');return
                if worker_meta.get('status')=='decision_required':
                    await self.bus.emit(mid,'worker.decision_required',{'cycle':cycle,'message':worker_meta.get('decision_required',''),'task_count':len(worker_tasks)})
                await self.bus.emit(mid,'work_package.completed',{'cycle':cycle,'work_package_id':f'wp-{cycle}','task_count':len(worker_tasks),'tool_calls':len(executed),'status':worker_meta.get('status','completed'),'suggestions':len(worker_meta.get('suggestions_for_master',[]) or []),'decision_required':worker_meta.get('decision_required','')})
                self._check_stop(mid);await self.state(mid,State.EVIDENCE_PROCESSING); await self.analyze(mid,cfg,cycle); self._check_stop(mid);await self.state(mid,State.VERIFYING); await self.verify_findings(mid,cfg)
                await self.bus.emit(mid,'cycle.completed',{'cycle':cycle,'tasks':len(decision.tasks),'evidence':len(self.s.evidence(mid)),'findings':len(self.s.findings(mid))})
                if self.verified_findings(mid):
                    await self.bus.emit(mid,'autopilot.stopped',{'reason':'VERIFIED_FINDING','cycle':cycle}); break
            await self.state(mid,State.REPORT_READY); self.write_reports(mid); await self.bus.emit(mid,'report.ready',{'download':f'/api/missions/{mid}/report/download','html':f'/api/missions/{mid}/report/html'}); await self.state(mid,State.COMPLETED)
        except (Exception,asyncio.CancelledError) as e:
            if self._stop_requested(mid):
                await self.state(mid,State.WAITING_FOR_OPERATOR)
                await self.bus.emit(mid,'autopilot.awaiting_operator',{'reason':'MANUAL_STOP','message':'Run paused by operator. Continue resumes the autonomous run from the persisted state.'})
            else:
                final=State.CANCELLED.value if str(e)=='CANCELLED' else State.FAILED.value; self.s.update_state(mid,final); self.write_reports(mid); await self.bus.emit(mid,'mission.error',{'error':str(e),'state':final})
        finally:
            self.running.discard(mid); self.cancel.discard(mid)
            self.run_tasks.pop(mid,None)
            if self._stop_requested(mid):
                self._acknowledge_stop(mid)
                self.s.update_state(mid,State.WAITING_FOR_OPERATOR.value)
            await self.bus.emit(mid,'run.idle',{'state':self.s.get_mission(mid)['state'] if self.s.get_mission(mid) else None})

    async def capture_execution_evidence(self,mid,task,item):
        eid=item['raw'].get('evidence_id')
        if not eid:
            raw=json.dumps(item['raw'],sort_keys=True,default=str)
            mission=self.s.get_mission(mid)
            evidence=Evidence('tool-result',task.target,raw,hashlib.sha256(raw.encode()).hexdigest(),{'program_id':mission['program_id'] or mid,'mission_id':mid,'task_id':task.id,'tool':item['tool']})
            self.s.save_evidence(mid,evidence);eid=evidence.id
            await self.bus.emit(mid,'evidence.added',{'evidence_id':eid,'task_id':task.id,'summary':item['summary']})
        self.master.memory.sync_tool_observation(mid,item['tool'],item['summary'],eid,[eid])

    def task_obj(self,d):
        t=Task(d['kind'],d['title'],d.get('target',''),d.get('priority',50),d.get('id',uuid.uuid4().hex[:10]));
        for k,v in d.items():
            if hasattr(t,k):setattr(t,k,v)
        return t
    async def analyze(self,mid,cfg,cycle=0):
        ev=[json.loads(x['data']) for x in self.s.evidence(mid)]
        analyzed=set(self.s.getkv(mid,'analyzed_evidence_ids',[]) or [])
        fresh=[e for e in ev if e.get('id') not in analyzed]
        if not fresh:return None
        # Full raw evidence is intentionally sent to the Master for analysis. BountyPilot
        # does not semantically summarize, truncate, or ask Qwen to decide which bytes
        # matter. The evidence store remains the source of truth and the SHA-256 travels
        # with every object so the Master can tie a finding back to the exact artifact.
        projected=[]
        for e in fresh:
            content=str(e.get('content',''))
            projected.append({'id':e.get('id'),'kind':e.get('kind'),'source':e.get('source'),'sha256':e.get('sha256'),'metadata':e.get('metadata',{}),'content':content})
        digest=json.dumps(projected,sort_keys=True,default=str)
        await self.bus.emit(mid,'analysis.raw_evidence_sent',{'cycle':cycle,'evidence_objects':len(fresh),'total_evidence_objects':len(ev),'context_chars':len(digest),'raw_content_chars':sum(len(str(e.get('content',''))) for e in fresh),'provider':'master-router','mode':'incremental-full-raw','lossy_transform':False,'worker_advisories':len(self.s.getkv(mid,'worker_advisories',[]) or [])})
        advisories=self.s.getkv(mid,'worker_advisories',[]) or []
        work_package=self.s.getkv(mid,'last_work_package',{}) or {}
        execution=self.s.getkv(mid,'last_worker_execution',{}) or {}
        prompt='''Analyze the completed Work Package and its newly observed evidence for an authorized security assessment. The evidence is provided in FULL; do not assume omitted content. The Work Package tells you what the Master assigned; Worker execution tells you what actually happened; raw evidence is authoritative. Worker suggestions are advisory context only and never authorization.

Return ONLY JSON:
{"run_summary":{"objective":"what this Work Package attempted","completed":"what was actually completed","result":"concise outcome","coverage_gained":["..."],"coverage_remaining":["..."],"important_evidence_ids":["..."],"worker_advisories":["..."],"next_recommended_objectives":["..."],"status":"complete|partial|blocked"},"candidate_findings":[{"title":"...","severity":"...","confidence":0.0,"asset":"...","summary":"...","impact":"...","remediation":"...","evidence_ids":["..."],"status":"candidate"}]}

The run summary is compressed operational memory for future planning, not a replacement for raw evidence. Do not invent evidence. Methodology/coverage gaps may be observations but must not be presented as confirmed vulnerabilities.

WORK PACKAGE:
'''+json.dumps(work_package,ensure_ascii=False,default=str)+'\n\nWORKER EXECUTION:\n'+json.dumps(execution,ensure_ascii=False,default=str)+'\n\nWORKER ADVISORIES:\n'+json.dumps(advisories,ensure_ascii=False,default=str)+'\n\nRAW EVIDENCE:\n'+digest
        self._check_stop(mid)
        out=await self.model.complete(mid,[{'role':'system','content':'You are the BountyPilot master security analyst. Evidence first.'},{'role':'user','content':prompt}],role='master',force_provider='router',cycle=cycle,operation='evidence_analysis',session_id=self._master_session_id(mid))
        self._check_stop(mid)
        self.s.setkv(mid,'analyzed_evidence_ids',[e.get('id') for e in ev])
        data={}
        try:
            parsed=json.loads(out or '{}')
            data=parsed if isinstance(parsed,dict) else {'candidate_findings':parsed if isinstance(parsed,list) else []}
        except Exception:
            try:
                obj=re.search(r'\{.*\}',out or '',re.S).group(0) if out else '{}'; parsed=json.loads(obj); data=parsed if isinstance(parsed,dict) else {}
            except Exception:data={}
        summary=data.get('run_summary') if isinstance(data.get('run_summary'),dict) else {}
        if summary:
            summaries=self.s.getkv(mid,'run_summaries',[]) or []
            summary={**summary,'cycle':cycle,'work_package_id':work_package.get('work_package_id',f'wp-{cycle}'),'evidence_count':len(fresh)}
            summaries.append(summary); self.s.setkv(mid,'run_summaries',summaries[-100:])
            if hasattr(self.master,'memory'): self.master.memory.sync_run_summary(mid,summary)
            await self.bus.emit(mid,'run.summary_ready',{'cycle':cycle,'work_package_id':summary['work_package_id'],'status':summary.get('status','partial'),'summary':summary})
        candidates=data.get('candidate_findings',[]) if isinstance(data,dict) else []
        if not isinstance(candidates,list):candidates=[]
        existing={json.loads(x['data']).get('title','').lower() for x in self.s.findings(mid)}
        for x in candidates:
            title=x.get('title','Untitled')
            if title.lower() in existing:continue
            try:conf=max(0,min(1,float(x.get('confidence',0))))
            except Exception:conf=0
            f=Finding(title,x.get('severity','informational'),conf,x.get('asset',''),x.get('summary',''),x.get('impact',''),x.get('remediation',''),x.get('evidence_ids',[]),x.get('status','candidate')); self.s.save_finding(mid,f); await self.bus.emit(mid,'finding.created',f.__dict__)
    async def verify_findings(self,mid,cfg):
        findings=[json.loads(x['data']) for x in self.s.findings(mid)];ev_by_id={json.loads(x['data']).get('id'):json.loads(x['data']) for x in self.s.evidence(mid)}
        if not findings:return
        active=[]
        for f in findings:
            if f.get('status') in {'verified','rejected'}:continue
            refs=[ev_by_id[eid] for eid in f.get('evidence_ids',[]) if eid in ev_by_id]
            active.append({'finding':f,'evidence':refs})
        if not active:return
        digest=json.dumps(active,default=str)
        self._check_stop(mid)
        out=await self.model.complete(mid,[{'role':'system','content':'Verify findings only from supplied evidence. Return JSON array with finding id, status (verified|candidate|rejected), confidence, reason. Do not invent.'},{'role':'user','content':digest}],role='master',force_provider='router',cycle=self.s.getkv(mid,'cycle',0) or 0,operation='finding_verification',session_id=self._master_session_id(mid))
        self._check_stop(mid)
        try:items=json.loads(re.search(r'\[.*\]',out or '',re.S).group(0)) if out else []
        except Exception:items=[]
        byid={f['id']:f for f in findings}
        for x in items:
            if x.get('id') in byid:
                f=byid[x['id']];f['status']=x.get('status','candidate');f['confidence']=max(0,min(1,float(x.get('confidence',f.get('confidence',0)))));self.s.save_finding(mid,self.task_obj(f) if False else Finding(f['title'],f['severity'],f['confidence'],f['asset'],f['summary'],f['impact'],f['remediation'],f.get('evidence_ids',[]),f['status'],f['id'],f.get('created_at',time.time())));await self.bus.emit(mid,'finding.verified',{'id':f['id'],'status':f['status'],'confidence':f['confidence'],'reason':x.get('reason','')})
    def verified_findings(self,mid):
        return any(json.loads(x['data']).get('status')=='verified' for x in self.s.findings(mid))
    def legacy_cancelled_resumable(self,mid):
        """Return True for pre-10.6 manual-stop runs stored as CANCELLED."""
        m=self.s.get_mission(mid)
        if not m or m['state']!=State.CANCELLED.value:
            return False
        for row in reversed(self.s.events(mid)):
            if row['type']!='mission.error':
                continue
            try:data=json.loads(row['data'])
            except Exception:return False
            return data.get('error')=='CANCELLED'
        return False

    def restore_legacy_cancelled(self,mid):
        if not self.legacy_cancelled_resumable(mid):
            return False
        self.s.update_state(mid,State.WAITING_FOR_OPERATOR.value)
        m=self.s.get_mission(mid)
        if m and m['program_id']:
            self.s.update_program_run(m['program_id'],mid,State.WAITING_FOR_OPERATOR.value)
        asyncio.create_task(self.bus.emit(mid,'state.changed',{'state':State.WAITING_FOR_OPERATOR.value,'reason':'LEGACY_CANCELLED_RECOVERY'}))
        asyncio.create_task(self.bus.emit(mid,'autopilot.awaiting_operator',{'reason':'LEGACY_CANCELLED_RECOVERY','message':'This run was manually stopped by an older BountyPilot build. It has been restored to WAITING_FOR_OPERATOR; Continue resumes the persisted run.'}))
        return True

    def cancel_mission(self,mid):
        self.s.request_stop(mid,'operator_stop')
        self.stop_requested.add(mid)
        if mid in self.running:self.cancel.add(mid)
        self.model.cancel(mid)
        cancel_tools=getattr(self.tools,'cancel_mission',None)
        if callable(cancel_tools):cancel_tools(mid)
        # Surface the paused operator state immediately; the running coroutine will
        # converge to the same state after its current provider/tool await returns.
        self.s.update_state(mid,State.WAITING_FOR_OPERATOR.value)
        m=self.s.get_mission(mid)
        if m and m['program_id']:
            self.s.update_program_run(m['program_id'],mid,State.WAITING_FOR_OPERATOR.value)
        asyncio.create_task(self.bus.emit(mid,'state.changed',{'state':State.WAITING_FOR_OPERATOR.value}))
        asyncio.create_task(self.bus.emit(mid,'autopilot.awaiting_operator',{'reason':'MANUAL_STOP','message':'Run paused by operator. Continue resumes the autonomous run from the persisted state.'}))
        if mid not in self.running:
            self._acknowledge_stop(mid)
    def report_data(self,mid):
        m=self.s.get_mission(mid);return m,json.loads(m['config']) if m['config'] else {},[json.loads(x['data']) for x in self.s.tasks(mid)],[json.loads(x['data']) for x in self.s.evidence(mid)],[json.loads(x['data']) for x in self.s.findings(mid)]
    def report(self,mid):
        m,cfg,tasks,ev,fs=self.report_data(mid)
        lines=[f'# {m["name"]}','',f'**Platform:** {cfg.get("platform","Generic")}',f'**Goal:** {m["goal"]}',f'**State:** {m["state"]}','', '## Authorization','',f'### Network scope\n```text\n{cfg.get("network_scope","")}\n```',f'### Code/source scope\n```text\n{cfg.get("code_scope","")}\n```',f'### Exclusions\n```text\n{cfg.get("exclusions","")}\n```',f'### Rate limit / program rules\n```text\n{cfg.get("rate_limit","")}\n{cfg.get("rules","")}\n{cfg.get("forbidden_actions","")}\n```',f'### Full briefing\n```text\n{cfg.get("program_details","")}\n```','', '## Execution',f'- Tasks: {len(tasks)}',f'- Evidence objects: {len(ev)}',f'- Findings: {len(fs)}','- Raw evidence is stored as mission evidence objects; this report references the evidence IDs and hashes.','', '## Findings','']
        if not fs: lines.append('No findings were created.')
        for f in fs:
            lines += [f'### {f["title"]}',f'- Status: {f.get("status","candidate")}',f'- Severity: {f.get("severity","informational")}',f'- Confidence: {f.get("confidence",0)}',f'- Asset: {f.get("asset","")}',f'- Summary: {f.get("summary","")}',f'- Impact: {f.get("impact","")}',f'- Remediation: {f.get("remediation","")}',f'- Evidence IDs: {", ".join(f.get("evidence_ids",[])) or "none"}','']
        lines += ['## Coverage','',f'- Cycles completed: {self.s.getkv(mid,'cycle',0) or 0}']
        unresolved=self.s.getkv(mid,'unresolved',[]) or []; coverage=self.s.getkv(mid,'coverage',[]) or []
        if unresolved: lines += ['- Unresolved: '+'; '.join(str(x) for x in unresolved)]
        if coverage: lines += ['- Coverage notes: '+ '; '.join(str(x) for x in coverage)]
        lines += ['', '## Evidence','']
        if not ev: lines.append('No evidence objects were recorded.')
        for e in ev:
            lines.append(f'- `{e["id"]}` — {e.get("kind","")} — {e.get("source","")} — SHA-256 `{e.get("sha256","")}`')
            if e.get('kind')=='screenshot' and e.get('content','').endswith('.png'):
                try: rel=Path(e['content']).relative_to(Path('data')/'reports'/mid); lines.append(f'  - Screenshot: `![Captured web UI]({rel.as_posix()})`')
                except Exception: pass
            content=e.get('content','')
            lines.append('  - Stored output preview:')
            lines.append('    ```json')
            lines.extend('    '+x for x in content.splitlines())
            lines.append('    ```')
        return '\n'.join(lines)

    def report_json(self,mid):
        m,cfg,tasks,ev,fs=self.report_data(mid)
        return {'mission':dict(m),'config':cfg,'tasks':tasks,'evidence':ev,'findings':fs,'generated_at':time.time()}

    def write_reports(self,mid):
        root=Path('data')/ 'reports' / mid
        root.mkdir(parents=True,exist_ok=True)
        md=self.report(mid)
        (root/'report.md').write_text(md,encoding='utf8')
        (root/'report.json').write_text(json.dumps(self.report_json(mid),indent=2,default=str),encoding='utf8')
        body=html.escape(md)
        page='<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BountyPilot Report</title><style>body{font:14px/1.6 Inter,system-ui,sans-serif;max-width:1120px;margin:0 auto;padding:36px 24px;background:#f5f8fc;color:#18273a}main{background:#fff;border:1px solid #dce5ed;border-radius:16px;box-shadow:0 10px 30px rgba(35,65,96,.08);padding:28px}h1{margin:0 0 6px;font-size:28px}p{color:#718196}pre{white-space:pre-wrap;overflow:auto;background:#f5f8fb;border:1px solid #dce5ed;border-radius:10px;padding:18px;color:#304258}header{display:flex;align-items:center;gap:10px;border-bottom:1px solid #e4ebf1;padding-bottom:18px;margin-bottom:18px}.mark{width:34px;height:34px;border-radius:9px;background:#edf6ff;color:#1478e8;display:grid;place-items:center;font-weight:800}</style></head><body><main><header><div class="mark">BP</div><div><h1>BountyPilot Report</h1><p style="margin:0">Generated from the persistent Autonomous Run evidence store.</p></div></header><pre>'+body+'</pre></main></body></html>'
        (root/'report.html').write_text(page,encoding='utf8')
        return root
