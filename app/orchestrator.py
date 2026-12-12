import json, re, hashlib
from dataclasses import dataclass, asdict
import uuid, os
from .memory import MemoryManager
from .tool_knowledge import ToolKnowledgeRAG
from .context import ContextBuilder

TOOL_FOR_KIND={'http':'network.http_get','dns':'network.dns','nmap':'network.nmap','httpx':'network.httpx','nuclei':'network.nuclei','repo_discover':'code.repo_discover','repo':'code.repo_scan','repo_info':'code.repo_info','screenshot':'web.screenshot','terminal':'terminal.exec'}

@dataclass
class MasterDecision:
    continue_assessment: bool
    reason: str
    cycle_goal: str
    tasks: list
    unresolved: list
    coverage: list

class MasterOrchestrator:
    def _master_provider(self):
        resolver=getattr(self.model,'master_provider',None)
        if callable(resolver):
            return resolver()
        return str(getattr(self.model,'last_provider',{}).get('master','router'))
    """Model Router is mission-level authority; local Qwen is the bounded worker."""
    def __init__(self,store,bus,policy,tools,model):
        self.s=store; self.bus=bus; self.policy=policy; self.tools=tools; self.model=model; self.memory=MemoryManager(store); self.context_builder=ContextBuilder(store); self.tool_rag=ToolKnowledgeRAG(store)
        self.sync_tool_knowledge()

    def sync_tool_knowledge(self):
        try:
            self.tool_rag.sync_capability_catalog(self.tools.catalog() if hasattr(self.tools,'catalog') else [])
        except Exception:
            pass

    def _extract_json(self,text):
        if not text:return None
        text=text.strip()
        for candidate in (text,):
            try:return json.loads(candidate)
            except Exception:pass
        m=re.search(r'```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```',text,re.S)
        if m:
            try:return json.loads(m.group(1))
            except Exception:pass
        for start in [text.find('{'),text.find('[')]:
            if start>=0:
                try:return json.loads(text[start:])
                except Exception:pass
        return None

    def _record_authorization_decision(self,mid,cycle,spec,allowed,reason):
        rows=self.s.getkv(mid,'authorization_decisions',[]) or []
        proposal_id=str(spec.get('_proposal_id') or f'wp-{cycle}-{hashlib.sha256(json.dumps({k:v for k,v in spec.items() if k != "_proposal_id"},sort_keys=True,default=str).encode()).hexdigest()[:10]}')
        item={'decision_id':f'auth-{uuid.uuid4().hex[:10]}','proposal_id':proposal_id,'cycle':cycle,'kind':spec.get('kind',''),'title':spec.get('title',''),'target':spec.get('target',''),'status':'accepted' if allowed else 'requires_operator','reason':reason,'authorization_authority':'bountypilot','enforced':True}
        if spec.get('authorization_basis'): item['authorization_basis']=spec.get('authorization_basis')
        rows.append(item)
        self.s.setkv(mid,'authorization_decisions',rows[-100:])
        self.memory.sync_authorization(mid,item)
        return item

    def _validate_master_task(self,mid,cycle,spec):
        """Deterministically authorize a Master task before it becomes Worker work."""
        kind=str(spec.get('kind','')).strip(); target=str(spec.get('target','')).strip(); args=dict(spec.get('args') or {})
        tool=TOOL_FOR_KIND.get(kind)
        if not target:return False,'TARGET_REQUIRED'
        if kind in {'http','screenshot'}:
            ok,reason=self.policy.check(tool,{'url':target})
        elif kind in {'dns','nmap','httpx','nuclei'}:
            ok,reason=self.policy.check(tool,{'host':target})
        elif kind in {'repo','repo_info'}:
            ok,reason=self.policy.check(tool,{'path':target} if kind=='repo' else {'repo':target})
        elif kind=='repo_discover':
            ok,reason=self.policy.check(tool,{'repo':target})
        elif kind=='terminal':
            command=str(args.get('command','')).strip()
            if not command:return False,'TERMINAL_COMMAND_REQUIRED'
            ok,reason=self.policy.check(tool,{'command':command,'_bountypilot_target':target})
        elif kind in {'burp','hexstrike'}:
            probe={**args,'_bountypilot_target':target}
            probe.setdefault('url' if target.startswith(('http://','https://')) else 'host',target)
            ok,reason=self.policy.check(str((spec.get('preferred_tools') or spec.get('allowed_tools') or ['burp.' if kind=='burp' else 'hexstrike.'])[0]),probe) if (spec.get('preferred_tools') or spec.get('allowed_tools')) else (self.policy._check_target(target))
        else:
            # Task kinds are descriptive labels, not a capability allowlist.
            # BountyPilot authorizes the concrete target; the Worker selects any
            # exposed capability or returns a clarification if one is unavailable.
            if target.startswith(('http://','https://')):ok,reason=self.policy._check_target(target)
            elif target.startswith(('git+','git@','ssh://')) or any(host in target for host in ('github.com/','gitlab.com/','bitbucket.org/')):ok,reason=self.policy._check_target(target)
            elif target.startswith(('/','./','~/','C:\\','D:\\')):ok,reason=self.policy._check_target(target)
            else:ok,reason=self.policy._check_target(target)
        return bool(ok),str(reason)

    def _validate_program_definition(self,mid,raw):
        """Validate Master interpretation without letting it expand stored authorization."""
        m=self.s.get_mission(mid); cfg=json.loads(m['config'] or '{}') if m else {}
        briefing=str(cfg.get('program_details',''))
        definition=raw.get('program_definition') if isinstance(raw,dict) else None
        if not isinstance(definition,dict):return None,[]
        accepted=[]; rejected=[]
        claims=definition.get('authorization_claims',[])
        if not isinstance(claims,list):claims=[]
        for claim in claims:
            if not isinstance(claim,dict):continue
            target=str(claim.get('target','')).strip(); quote=str(claim.get('basis_quote','')).strip()
            if not target or not quote:
                rejected.append({'target':target,'reason':'AUTHORIZATION_CLAIM_MISSING_TARGET_OR_BASIS_QUOTE'});continue
            if quote not in briefing:
                rejected.append({'target':target,'reason':'BASIS_QUOTE_NOT_FOUND_IN_ORIGINAL_BRIEFING'});continue
            kind=str(claim.get('kind','host')).lower()
            if kind in {'url','host','domain','ip'}:
                ok,reason=(self.policy.scope.check_url(target) if target.startswith(('http://','https://')) else self.policy.scope.check_host(target))
            elif kind in {'repo','repository'}:
                ok,reason=self.policy.scope.check_repo(target)
            else:
                ok,reason=False,'UNSUPPORTED_AUTHORIZATION_CLAIM_KIND'
            if ok:accepted.append({'target':target,'kind':kind,'basis_quote':quote})
            else:rejected.append({'target':target,'reason':reason,'basis_quote':quote})
        result={'summary':str(definition.get('summary','')),'accepted_claims':accepted,'rejected_claims':rejected,'ambiguities':[str(x) for x in definition.get('ambiguities',[]) if isinstance(x,(str,int,float))]}
        return result,rejected

    def compact_context(self,mid,cycle):
        m=self.s.get_mission(mid); cfg=json.loads(m['config'] or '{}') if m else {}
        program=self.s.get_program(m['program_id']) if m and m['program_id'] else None
        program_runs=[]
        if program:
            for r in self.s.program_runs(program['id'])[:int(os.getenv('MASTER_CONTEXT_HISTORY_RUNS','3') or 3)]:
                rcfg=json.loads(r['config'] or '{}')
                program_runs.append({'run_id':r['id'],'state':r['state'],'updated':r['updated'],'cycle':self.s.getkv(r['id'],'cycle',0) or 0,'evidence_count':len(self.s.evidence(r['id'])),'finding_count':len(self.s.findings(r['id'])),'goal':r['goal'],'platform':rcfg.get('platform',program['platform'])})
        tasks=[json.loads(x['data']) for x in self.s.tasks(mid)]
        fs=[json.loads(x['data']) for x in self.s.findings(mid)]
        ev=[json.loads(x['data']) for x in self.s.evidence(mid)]
        # Planning uses a compact evidence index. Full raw evidence is sent only to
        # the dedicated evidence-analysis pass when it first appears.
        evidence_view=[]
        analyzed=set(self.s.getkv(mid,'analyzed_evidence_ids',[]) or [])
        for e in ev[-int(os.getenv('MASTER_CONTEXT_EVIDENCE','12') or 12):]:
            content=str(e.get('content',''))
            evidence_view.append({'id':e.get('id'),'kind':e.get('kind'),'source':e.get('source'),'sha256':e.get('sha256'),'content_chars':len(content),'analysis_status':'analyzed' if e.get('id') in analyzed else 'pending'})
        active_tasks=[t for t in tasks if t.get('status') not in {'done','failed'}][-int(os.getenv('MASTER_CONTEXT_TASKS','8') or 8):]
        recent_tasks=[t for t in tasks if t.get('status') in {'done','failed'}][-6:]
        # Build a relevance-ranked memory view across the whole Program, not just this run.
        # This is the contextual-memory equivalent of selectively retrieving prior chats:
        # history is persisted once, then only relevant derived memories are packed into the
        # stateless Master request. Raw evidence is never placed in this memory packet.
        query=' '.join([str(m['goal'] if m else ''),str(self.s.getkv(mid,'mission_plan',{})),str(self.s.getkv(mid,'coverage',[])),str(self.s.getkv(mid,'unresolved',[])),str(self.s.getkv(mid,'operator_hint',''))])
        for f in fs[-20:]: self.memory.sync_finding(mid,f)
        program_definition=self.s.getkv(mid,'program_definition',None)
        if program_definition:
            self.memory.upsert(mid,'program','Program Definition',json.dumps(program_definition,ensure_ascii=False,sort_keys=True,default=str),source_ids=['program-definition'])
        snapshot={
            'program_id':program['id'] if program else None,
            'active_run_id':mid,
            'goal':m['goal'] if m else '',
            'cycle':cycle,
            'coverage':self.s.getkv(mid,'coverage',[]) or [],
            'unresolved':self.s.getkv(mid,'unresolved',[]) or [],
            'run_count':len(program_runs),
            'finding_ids':[f.get('id') for f in fs[-20:] if f.get('id')],
            'evidence_ids':[e.get('id') for e in ev[-20:] if e.get('id')],
        }
        self.memory.sync_program_snapshot(mid,snapshot)
        working={
            'cycle':cycle,'goal':m['goal'] if m else '',
            'coverage':self.s.getkv(mid,'coverage',[]) or [],
            'unresolved':self.s.getkv(mid,'unresolved',[]) or [],
            'active_task_ids':[t.get('id') for t in active_tasks if t.get('id')],
            'recent_finding_ids':[f.get('id') for f in fs[-int(os.getenv('MASTER_CONTEXT_FINDINGS','8') or 8):] if f.get('id')],
            'evidence_ids':[e.get('id') for e in ev[-8:] if e.get('id')],
            'master_decision_summary':self.s.getkv(mid,'master_decision_summary',''),
        }
        self.memory.sync_working_state(mid,working)
        memory_budget=int(os.getenv('MEMORY_CONTEXT_BUDGET_CHARS','7000') or 7000)
        memory_limit=int(os.getenv('MEMORY_RETRIEVAL_LIMIT','18') or 18)
        memory_context=self.memory.context_packet(mid,query=query,budget_chars=memory_budget,retrieval_limit=memory_limit)
        retrieved=self.memory.program_memory(mid,query=query,budget_chars=memory_budget)
        run_summaries=[x for x in retrieved if x.get('kind')=='run'][:6]
        authorization_memory=[x for x in retrieved if x.get('kind')=='authorization'][:6]
        finding_memory=[x for x in retrieved if x.get('kind')=='finding'][:6]
        operator_memory=[x for x in retrieved if x.get('kind')=='operator'][:4]
        memory_graph=self.memory.graph(mid,[x.get('memory_id') for x in retrieved],limit=80)
        temporal_observations=[]
        for row in self.s.observations(mid)[:20]:
            state=str(row['temporal_state'] or 'active') if 'temporal_state' in row.keys() else 'active'
            if state in {'superseded','retracted'}:continue
            temporal_observations.append({'id':row['id'],'statement':row['statement'],'source_ids':json.loads(row['source_ids'] or '[]'),
                'observed_at':row['observed_at'] if 'observed_at' in row.keys() else row['created'],
                'recorded_at':row['recorded_at'] if 'recorded_at' in row.keys() else row['created'],
                'temporal_state':state,'source_revision':row['source_revision'] if 'source_revision' in row.keys() else '',
                'scope_revision':row['scope_revision'] if 'scope_revision' in row.keys() else '',
                'authorization_revision':row['authorization_revision'] if 'authorization_revision' in row.keys() else '',
                'revalidate_after':row['revalidate_after'] if 'revalidate_after' in row.keys() else None,
                'supersedes_id':row['supersedes_id'] if 'supersedes_id' in row.keys() else '',
                'retracts_id':row['retracts_id'] if 'retracts_id' in row.keys() else '',
                'contradiction_key':row['contradiction_key'] if 'contradiction_key' in row.keys() else ''})
        briefing=str(cfg.get('program_details',''))
        return {'mission':{'id':mid,'name':m['name'],'goal':m['goal'],'state':m['state'],'cycle':cycle},
          'program':{'id':program['id'],'name':program['name'],'goal':program['goal'],'platform':program['platform'],'state':program['state'],'active_run_id':program['active_run_id'],'previous_runs':program_runs} if program else None,
          'authorization':{'platform':cfg.get('platform','Generic'),'network_scope':cfg.get('network_scope',''),'code_scope':cfg.get('code_scope',''),'exclusions':cfg.get('exclusions',''),'rules':cfg.get('rules',''),'rate_limit':cfg.get('rate_limit',''),'forbidden_actions':cfg.get('forbidden_actions','')},
          'briefing':briefing if not self.s.getkv(mid,'initial_briefing_delivered',False) else '','briefing_reference':{'stored':bool(briefing),'chars':len(briefing),'sha256':hashlib.sha256(briefing.encode()).hexdigest() if briefing else str(self.s.getkv(mid,'original_briefing_sha256','')),'delivery':'complete_initial_only'},
          'program_definition':program_definition or {},
          'stored_program_context':'BountyPilot retrieved the persistent Program record and previous run metadata; the Master does not access the SQLite file directly. Authorization decisions below are the authoritative decisions from earlier Master proposals. Accepted means only that exact proposal passed the BountyPilot gate; rejected means it was not authorized and must not be resubmitted unchanged.','operator_hint':str(self.s.getkv(mid,'operator_hint','')),'mission_plan':self.s.getkv(mid,'mission_plan',{}),'scope':self.policy.scope.summary(),
          'active_tasks':[{'id':t.get('id'),'kind':t.get('kind'),'title':t.get('title'),'target':t.get('target'),'status':t.get('status'),'summary':t.get('result_summary',{})} for t in active_tasks],
          'recent_task_results':[{'id':t.get('id'),'kind':t.get('kind'),'title':t.get('title'),'target':t.get('target'),'status':t.get('status'),'summary':t.get('result_summary',{})} for t in recent_tasks],
          'evidence_manifest':evidence_view,
          'findings':[{'id':f.get('id'),'title':f.get('title'),'severity':f.get('severity'),'confidence':f.get('confidence'),'status':f.get('status'),'asset':f.get('asset'),'summary':f.get('summary',''),'evidence_ids':f.get('evidence_ids',[])} for f in fs[-8:]],
          'coverage':self.s.getkv(mid,'coverage',[]),'unresolved':self.s.getkv(mid,'unresolved',[]),'run_summaries':run_summaries,'authorization_decisions':(self.s.getkv(mid,'authorization_decisions',[]) or [])[-8:],
          'retrieved_memory':{'runs':run_summaries,'authorization':authorization_memory,'findings':finding_memory,'operator':operator_memory,'graph':memory_graph,'retrieval_query':query},'memory_context':memory_context,
          'temporal_observations':temporal_observations,
          'authorization_feedback':(self.s.getkv(mid,'authorization_feedback',[]) or [])[-6:],
          'master_decision_summary':self.s.getkv(mid,'master_decision_summary',''),'context_meta':{'architecture':'application_stateful_facade_over_stateless_router','memory_layers':memory_context.get('layers',{}),'memory_count':memory_context.get('count',0),'memory_chars':memory_context.get('chars',0),'memory_budget_chars':memory_context.get('budget_chars',memory_budget)},'worker_advisories':(self.s.getkv(mid,'worker_advisories',[]) or [])[-6:],'capabilities':self.tools.catalog() if hasattr(self.tools,'catalog') else [],
          'tool_knowledge':{'mode':'local-rag-on-demand','index':'tool_knowledge','offline':True,'search_tool':'knowledge.search'},
          'worker_profile':{'model':'Qwen3-14B','role':'operational executor','strengths':['structured tool selection','terminal/tool execution','following detailed procedures','parsing command output','collecting evidence','iterative local execution within an assigned work package'],'behavioral_boundary':['does not own mission-level planning','does not expand authorization','does not invent permissions','does not decide mission completion','can suggest useful next operational or strategic questions to the Master'], 'constraints':['do not expand authorization','do not invent permissions','do not decide mission completion','return decision_required when a strategic choice is genuinely needed'],'execution':'Qwen may execute a complete ordered work package locally. Model Router is not called for each physical command.'}}

    async def decide(self,mid,cycle,completion_challenge=False):
        # Semantic memory is an optional retrieval accelerator. It never changes the
        # authorization/evidence authority chain and failures fall back to FTS5.
        await self.bus.emit(mid,'memory.retrieval.started',{'cycle':cycle,'mode':'hybrid','layers':['working','episodic','semantic','procedural','temporal'],'purpose':'compile relevant persistent context for Master'})
        if hasattr(self,'memory') and getattr(self.model,'embedding_enabled',False):
            try:
                await self.bus.emit(mid,'memory.semantic.started',{'cycle':cycle,'mode':'optional-embedding-accelerator'})
                await self.memory.index_pending_embeddings(mid,self.model,program=True,limit=16,cycle=cycle)
                q=' '.join([str((self.s.get_mission(mid) or {}).get('goal','')),str(self.s.getkv(mid,'mission_plan',{})),str(self.s.getkv(mid,'coverage',[])),str(self.s.getkv(mid,'unresolved',[])),str(self.s.getkv(mid,'operator_hint',''))])
                await self.memory.prepare_semantic_query(mid,q,self.model,cycle=cycle)
                await self.bus.emit(mid,'memory.semantic.finished',{'cycle':cycle,'mode':'embedding-ready'})
            except Exception as exc:
                await self.bus.emit(mid,'memory.semantic.fallback',{'cycle':cycle,'reason':str(exc)[:300]})
        ctx=self.compact_context(mid,cycle)
        await self.bus.emit(mid,'memory.retrieval.finished',{'cycle':cycle,'count':ctx.get('context_meta',{}).get('memory_count',0),'chars':ctx.get('context_meta',{}).get('memory_chars',0),'budget_chars':ctx.get('context_meta',{}).get('memory_budget_chars',0),'mode':'hybrid-with-fts5-fallback'})
        master_system='You are BountyPilot\'s MASTER ORCHESTRATOR. Decide WHAT authorized work happens next. Do not execute commands, invent scope, or claim vulnerabilities without evidence. The local Qwen worker executes your bounded tasks. BountyPilot mechanically checks target authorization; the gateway handles capability availability and execution safety.\n\nThe initial briefing defines the authorized mission. At the first planning pass, build a practical coverage plan from that briefing and store objectives that can be worked through over subsequent cycles. The worker may execute the supplied objectives. BountyPilot independently checks target authorization for every tool request.\n\nA Master completion proposal is NOT permission to terminate the mission. BountyPilot only marks a mission complete after a verified finding requires reporting, or after the operator explicitly stops it. If the current plan appears exhausted, identify the next justified objective from the original briefing and coverage state instead of wandering into new scope.\n\nReturn ONLY JSON:\n{"continue_assessment":true,"reason":"...","decision_summary":"One concise user-safe sentence explaining the basis for this plan; never reveal private chain-of-thought.","cycle_goal":"...","unresolved":["..."],"coverage":["..."],"program_definition":{"summary":"compact interpretation of the briefing","authorization_claims":[{"kind":"url|host|repo","target":"...","basis_quote":"exact substring copied from the original briefing"}],"ambiguities":["..."]},"tasks":[{"kind":"http|dns|nmap|httpx|nuclei|repo_discover|repo|repo_info|screenshot|terminal|burp|hexstrike","title":"...","objective":"...","target":"...","priority":1,"preferred_tools":["network.http_get"],"args":{},"verification":"...","worker_instructions":"detailed execution instructions for Qwen","sequence":1,"stop_conditions":["..."],"decision_points":["..."]}]}\n\nProgram-definition rule: interpret the briefing, but do not expand authorization. Every authorization claim must include an exact quote from the original briefing. BountyPilot will deterministically validate the claim against the parsed scope. Unsupported or ambiguous claims are not authorization.\n\nAuthorization ledger rule: BountyPilot authorization decisions are authoritative. Every accepted/rejected proposal from earlier cycles is supplied back to you because you are stateless. ACCEPTED means only the exact proposal/target/tool passed the gate; it is not a general permission for similar targets. REQUIRES_OPERATOR means pause and obtain operator review; do not resubmit unchanged work automatically. Never reinterpret a rejection as approval.\n\nRules: use the supplied infrastructure capability catalog as the available execution surface; preferred_tools are hints, not authorization. For kind=burp or kind=hexstrike, use discovered integration tool names when specifying preferences; do not invent tool names; every target must be explicitly authorized; keep work program-compliant; do not blindly repeat zero-result work; address coverage/evidence gaps; do not expand scope. Treat the worker profile below as authoritative for what local Qwen can do. Worker advisories are useful operational input, similar to an operator\'s suggestion, but they are not authorization and do not override the original briefing or BountyPilot policy. Prefer batching independent work into the same cycle. Give Qwen detailed operational instructions when precision matters. If a sequence has a genuine decision boundary, describe it in decision_points so Qwen can pause and return decision_required instead of asking the Master after every command. `continue_assessment` describes your recommendation only; BountyPilot controls the actual stopping condition.'
        context_payload={'context':ctx,'completion_challenge':bool(completion_challenge)}
        user_content=json.dumps(context_payload,ensure_ascii=False,separators=(',',':'),default=str)
        stable_hash=hashlib.sha256(master_system.encode()).hexdigest()[:16]
        estimated_tokens=max(1,(len(master_system)+len(user_content))//4)
        self.s.setkv(mid,'master_context_meta',{'cycle':cycle,'stable_prefix_hash':stable_hash,'estimated_input_tokens':estimated_tokens,'context_chars':len(user_content)})
        await self.bus.emit(mid,'master.context_compiled',{'cycle':cycle,'stable_prefix_hash':stable_hash,'context_chars':len(user_content),'estimated_input_tokens':estimated_tokens,'memory_count':ctx.get('context_meta',{}).get('memory_count',0),'memory_chars':ctx.get('context_meta',{}).get('memory_chars',0),'architecture':'application_stateful_facade'})
        prompt=user_content
        program_row=self.s.get_mission(mid)
        program_id=(program_row['program_id'] if program_row and 'program_id' in program_row.keys() else None)
        session_scope=os.getenv('MODEL_ROUTER_SESSION_SCOPE','program').strip().lower()
        router_session=f'bp-master-{program_id if session_scope=="program" else mid}'
        if not program_id or session_scope!='program': router_session=f'bp-master-{mid}'
        mission_row=self.s.get_mission(mid)
        refs=[{'type':'mission','id':mid,'version':mission_row['updated'] if mission_row else None,'reason':'mandatory_control_state'}]
        if program_id: refs.append({'type':'program','id':program_id,'version':program_row['updated'] if program_row else None,'reason':'same_program_context'})
        refs.extend({'type':'evidence','id':str(x.get('id')),'version':x.get('sha256'),'reason':'evidence_manifest'} for x in ctx.get('evidence_manifest',[]) if x.get('id'))
        refs.extend({'type':'task','id':str(x.get('id')),'version':x.get('updated_at'),'reason':'active_or_recent_task'} for x in (ctx.get('active_tasks',[])+ctx.get('recent_task_results',[])) if x.get('id'))
        refs.extend({'type':'memory_projection','id':str(x.get('memory_id')),'version':x.get('updated'),'reason':'ranked_same_program_retrieval'} for x in ctx.get('memory_context',{}).get('memories',[]) if x.get('memory_id'))
        refs.extend({'type':'observation','id':str(x.get('id')),'version':x.get('recorded_at'),'reason':x.get('temporal_state','active')} for x in ctx.get('temporal_observations',[]) if x.get('id'))
        context_bundle=self.context_builder.build(mid,'master',[{'role':'system','content':master_system},{'role':'user','content':prompt}],source_refs=refs,policy_version='target-only-v1')
        context_messages=context_bundle['messages']; context_id=context_bundle['manifest']['context_id']; prompt=context_messages[-1]['content']
        self.s.setkv(mid,'master_context_meta',{'cycle':cycle,'context_id':context_id,'payload_sha256':context_bundle['manifest']['payload_sha256'],'estimated_input_tokens':context_bundle['manifest']['estimated_tokens'],'context_chars':context_bundle['manifest']['input_chars']})
        await self.bus.emit(mid,'context.prepared',{'context_id':context_id,'cycle':cycle,'role':'master','generation':context_bundle['manifest']['generation'],'payload_sha256':context_bundle['manifest']['payload_sha256'],'source_count':context_bundle['manifest']['source_count'],'redaction_count':context_bundle['manifest']['redaction_count'],'excluded_fields':context_bundle['manifest']['excluded_fields'],'estimated_tokens':context_bundle['manifest']['estimated_tokens']})
        await self.bus.emit(mid,'master.started',{'cycle':cycle,'provider':'router','context_id':context_id,'context_chars':len(prompt),'stable_prefix_hash':stable_hash,'session_scope':session_scope})
        out=await self.model.complete(mid,context_messages,role='master',force_provider='router',cycle=cycle,operation='planning',session_id=router_session,context_id=context_id)
        if not out:
            d=MasterDecision(True,'MASTER_UNAVAILABLE','Waiting for verified Model Router inference',[],['Model Router inference is required for mission planning'],[])
            self.s.setkv(mid,'master_last',asdict(d)); self.s.setkv(mid,'unresolved',d.unresolved); self.s.setkv(mid,'coverage',d.coverage)
            await self.bus.emit(mid,'master.unavailable',{'cycle':cycle,'reason':'MASTER_UNAVAILABLE','detail':self.model.last_error.get('master','unknown')}); return d
        if not self.s.getkv(mid,'initial_briefing_delivered',False):
            self.s.setkv(mid,'initial_briefing_delivered',True)
            await self.bus.emit(mid,'briefing.delivered_to_master',{'cycle':cycle,'chars':len(str((dict(self.s.get_mission(mid)) if self.s.get_mission(mid) else {}).get('config') or '')),'sha256':self.s.getkv(mid,'original_briefing_sha256','')})
        raw=self._extract_json(out) or {}
        if not isinstance(raw,dict):raw={}
        program_definition,definition_rejections=self._validate_program_definition(mid,raw)
        if program_definition is not None:
            self.s.setkv(mid,'program_definition',program_definition)
            for rej in definition_rejections:
                self._record_authorization_decision(mid,cycle,{'kind':'program-definition','title':'Master authorization claim','target':rej.get('target','')},False,rej.get('reason','PROGRAM_DEFINITION_REJECTED'))
            await self.bus.emit(mid,'master.program_definition',{'cycle':cycle,'accepted_claims':len(program_definition.get('accepted_claims',[])),'rejected_claims':len(program_definition.get('rejected_claims',[])),'ambiguities':len(program_definition.get('ambiguities',[]))})
        validated=[]; rejected=[]
        for x in raw.get('tasks',[]) if isinstance(raw.get('tasks',[]),list) else []:
            if not isinstance(x,dict):continue
            kind=str(x.get('kind','')).strip(); target=str(x.get('target','')).strip(); tool=TOOL_FOR_KIND.get(kind)
            if not kind or not target:
                rejected.append({'target':target,'reason':'INVALID_TASK_SCHEMA'});continue
            preferred=[str(v).strip() for v in (x.get('preferred_tools') or x.get('allowed_tools') or []) if isinstance(v,(str,int,float)) and str(v).strip()]
            # preferred_tools are advisory context only. Preserve Master intent;
            # BountyPilot never turns the catalog into a Worker tool allowlist.
            try:priority=int(x.get('priority',50))
            except Exception:priority=50
            spec={'kind':kind,'title':str(x.get('title') or x.get('objective') or kind),'objective':str(x.get('objective','')),'target':target,'priority':priority,'preferred_tools':preferred,'args':x.get('args') if isinstance(x.get('args'),dict) else {},'verification':str(x.get('verification','')),'worker_instructions':str(x.get('worker_instructions','')),'sequence':int(x.get('sequence',len(validated)+1) or len(validated)+1),'stop_conditions':[str(v) for v in x.get('stop_conditions',[]) if isinstance(v,(str,int,float))] if isinstance(x.get('stop_conditions',[]),list) else [],'decision_points':[str(v) for v in x.get('decision_points',[]) if isinstance(v,(str,int,float))] if isinstance(x.get('decision_points',[]),list) else []}
            ok,reason=self._validate_master_task(mid,cycle,spec)
            self._record_authorization_decision(mid,cycle,spec,ok,reason)
            spec['_proposal_id']=f'wp-{cycle}-{hashlib.sha256(json.dumps({k:v for k,v in spec.items() if k != "_proposal_id"},sort_keys=True,default=str).encode()).hexdigest()[:10]}'
            if not ok:
                rejected.append({'proposal_id':spec['_proposal_id'],'kind':kind,'title':spec['title'],'target':target,'reason':reason})
                await self.bus.emit(mid,'authorization.required',{'cycle':cycle,'proposal_id':spec['_proposal_id'],'kind':kind,'title':spec['title'],'target':target,'reason':reason,'authorization_boundary':'bountypilot','action':'do_not_execute'})
                continue
            validated.append(spec)
        feedback=self.s.getkv(mid,'authorization_feedback',[]) or []
        for r in rejected:
            feedback.append({'cycle':cycle,'proposal_id':r.get('proposal_id',''),'status':'rejected','kind':r.get('kind',''),'title':r.get('title',''),'target':r.get('target',''),'reason':r.get('reason',''),'instruction':'Do not resubmit unchanged.'})
        for v in validated:
            feedback.append({'cycle':cycle,'proposal_id':v.get('_proposal_id',''),'status':'accepted','kind':v.get('kind',''),'title':v.get('title',''),'target':v.get('target',''),'reason':'BountyPilot authorization gate passed','instruction':'Authorized for this exact proposal only.'})
        self.s.setkv(mid,'authorization_feedback',feedback[-50:])
        if rejected:self.s.setkv(mid,'last_plan_rejections',rejected)
        raw_continue=bool(raw.get('continue_assessment',bool(validated)))
        reason=str(raw.get('reason',''))
        if rejected:
            signature=hashlib.sha256(json.dumps(rejected,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
            previous=self.s.getkv(mid,'rejected_plan_signature',None)
            repeats=int(self.s.getkv(mid,'rejected_plan_repeats',0) or 0)
            repeats=repeats+1 if previous==signature else 1
            self.s.setkv(mid,'rejected_plan_signature',signature); self.s.setkv(mid,'rejected_plan_repeats',repeats)
            # Preserve authorized work from a mixed plan. Rejected proposals are
            # surfaced as operator-review decisions and are never executed. The
            # mission may continue with validated tasks so an unsafe proposal does
            # not unnecessarily discard safe work from the same planning pass.
            reason='MASTER_PARTIAL_AUTHORIZATION_REVIEW' if validated else 'MASTER_PLAN_REQUIRES_OPERATOR'
            raw_continue=bool(validated)
        elif validated:
            self.s.setkv(mid,'rejected_plan_repeats',0)
        d=MasterDecision(raw_continue,reason,str(raw.get('cycle_goal','')),validated,[str(x) for x in raw.get('unresolved',[]) ] if isinstance(raw.get('unresolved',[]),list) else [],[str(x) for x in raw.get('coverage',[])] if isinstance(raw.get('coverage',[]),list) else [])
        plan=self.s.getkv(mid,'mission_plan',None) or {'created_cycle':cycle,'objectives':[]}
        plan.update({'last_cycle':cycle,'cycle_goal':d.cycle_goal,'coverage':d.coverage,'last_reason':d.reason})
        existing={(x.get('kind'),x.get('target'),x.get('title')) for x in plan.get('objectives',[]) if isinstance(x,dict)}
        for x in d.tasks:
            key=(x['kind'],x['target'],x['title'])
            if key not in existing:
                plan.setdefault('objectives',[]).append({'cycle':cycle,'kind':x['kind'],'title':x['title'],'objective':x['objective'],'target':x['target'],'verification':x['verification'],'status':'assigned'})
        self.s.setkv(mid,'mission_plan',plan)
        self.s.setkv(mid,'master_last',asdict(d)); self.s.setkv(mid,'unresolved',d.unresolved); self.s.setkv(mid,'coverage',d.coverage)
        self.memory.sync_decision(mid,cycle,str(raw.get('decision_summary','')),d.cycle_goal,d.coverage,d.unresolved,source_id=f'master-decision-{cycle}-{'challenge' if completion_challenge else 'planning'}')
        if d.tasks:
            await self.bus.emit(mid,'master.plan_ready',{'cycle':cycle,'goal':d.cycle_goal,'task_count':len(d.tasks),'tasks':[{'kind':x['kind'],'title':x['title'],'target':x['target'],'objective':x['objective'],'verification':x['verification']} for x in d.tasks]})
        decision_event=asdict(d); decision_event['decision_summary']=str(raw.get('decision_summary','')); await self.bus.emit(mid,'master.decision',decision_event); return d

    async def worker_execute_batch(self,mid,tasks,cycle):
        """Execute one Master-issued work package through a local Qwen tool/result loop."""
        provider='local'
        profile={'worker':'Qwen local worker','role':'operational executor','capabilities':['network reconnaissance','HTTP requests','DNS resolution','service/version inventory','baseline vulnerability templates','local repository discovery/inspection','terminal execution','web screenshots','structured evidence collection','Burp MCP tools when connected','HexStrike tools when connected'],'behavior':['execute the supplied ordered work package','follow detailed worker_instructions','choose from the supplied infrastructure capabilities; do not invent executable tool names','use exact prior tool results to continue package execution when appropriate','return decision_required when a strategic choice is outside the package','do not declare the overall mission complete'],'not_responsible_for':['mission planning','final completion decision','final vulnerability verification']}
        package=[{'id':t['id'],'kind':t.get('kind'),'title':t.get('title'),'objective':t.get('objective',''),'target':t.get('target',''),'preferred_tools':t.get('preferred_tools',t.get('allowed_tools',[])),'args':t.get('args',{}),'verification':t.get('verification',''),'worker_instructions':t.get('worker_instructions',''),'sequence':t.get('sequence',0),'stop_conditions':t.get('stop_conditions',[]),'decision_points':t.get('decision_points',[])} for t in tasks]
        package_hash=hashlib.sha256(json.dumps(package,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
        mission_row=self.s.get_mission(mid)
        legacy_ephemeral = mission_row is None
        mission_config=json.loads(mission_row['config'] or '{}') if mission_row else {}
        wp_id=f'wp-{cycle}'
        scope_revision_id=str(mission_config.get('scope_revision_id') or '')
        authorization_revision=hashlib.sha256(json.dumps({k:mission_config.get(k,'') for k in ('network_scope','code_scope','exclusions','rules','rate_limit','forbidden_actions')},sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
        if not legacy_ephemeral:
            self.s.save_work_package(mid,wp_id,cycle,'admitted',str(self.s.getkv(mid,'mission_plan',{}).get('goal','') or ''),package,package_hash,scope_revision_id,authorization_revision)
        memory_query=' '.join(str(t.get(k,'')) for t in tasks for k in ('title','objective','target'))
        try:
            await self.memory.index_pending_embeddings(mid,self.model,program=True,limit=24,cycle=cycle)
            await self.memory.prepare_semantic_query(mid,memory_query,self.model,cycle=cycle)
        except Exception:
            pass
        worker_memory=self.memory.worker_context_packet(mid,memory_query,budget_chars=int(os.getenv('WORKER_MEMORY_BUDGET_CHARS','5000') or 5000),retrieval_limit=int(os.getenv('WORKER_MEMORY_RESULTS','12') or 12))
        self.s.setkv(mid,'last_worker_memory',worker_memory)
        system='''You are BountyPilot's LOCAL QWEN WORKER. The Model Router is the strategic Master. Execute the supplied work package in detail. You may reason locally about execution order and provide useful observations or suggestions to the Master after seeing tool results. BountyPilot checks target authorization independently before execution. A local offline knowledge.search capability is available on demand for exact tool syntax, option meaning, output interpretation, and workflow details. Use knowledge.search ONLY when your model knowledge is insufficient or you are genuinely uncertain about how to use the tool in the current Work Package; do not call it merely to confirm information you already know. If you know the tool and procedure, execute the Work Package directly. Knowledge retrieval is guidance, not authorization. Continue within the supplied work package and return decision_required when a genuine strategic boundary is reached. Persistent worker memory is bounded operational continuity from previous cycles; raw evidence stored by BountyPilot is authoritative; private reasoning is not persisted; do not retrieve more memory mid-package. If a tool result reports TOOL_NOT_INSTALLED, return decision_required with the missing binary so BountyPilot can present the operator installation decision. Return ONLY JSON: {"status":"completed|decision_required|blocked|continue","execution_summary":"One concise user-safe sentence about what was accomplished or observed; never reveal private chain-of-thought.","tool_calls":[{"task_id":"...","tool":"capability.tool.name|knowledge.search","args":{}}],"notes":"operational report","suggestions_for_master":["useful observation or suggested next investigation"],"decision_required":"..."}. Raw tool output is stored separately by BountyPilot and is authoritative.'''
        self.s.setkv(mid,'last_work_package',{'cycle':cycle,'work_package_id':wp_id,'sha256':package_hash,'tasks':package})
        conversation=[{'role':'system','content':system},{'role':'user','content':json.dumps({'cycle':cycle,'worker_profile':profile,'work_package_id':wp_id,'work_package_sha256':package_hash,'worker_memory':worker_memory,'memory_contract':{'purpose':'bounded cross-cycle operational continuity','raw_evidence_authoritative':True,'private_reasoning_persisted':False,'retrieve_more_mid_package':False},'work_package':package},ensure_ascii=False)}]
        await self.bus.emit(mid,'work_package.started',{'cycle':cycle,'work_package_id':wp_id,'work_package_sha256':package_hash,'task_count':len(tasks),'tasks':[{'id':t['id'],'sequence':t.get('sequence',0),'kind':t.get('kind'),'title':t.get('title'),'target':t.get('target'),'objective':t.get('objective','')} for t in tasks],'master':'model-router','worker':'qwen3-14b'})
        await self.bus.emit(mid,'worker.started',{'task_count':len(tasks),'provider_requested':provider,'cycle':cycle,'mode':'batched-work-package','master':'model-router','worker':'qwen3-14b','work_package_id':wp_id,'work_package_sha256':package_hash})
        executed=[]; iteration=0; raw={'status':'continue','notes':'','suggestions_for_master':[],'decision_required':''}; all_advisories=[]
        while True:
            iteration+=1
            if self.s.getkv(mid,'stop_requested',False):
                raw={'status':'blocked','decision_required':'Operator STOP is authoritative.'}
                break
            if legacy_ephemeral:
                context_id=''
                worker_messages=conversation
            else:
                source_refs=[{'type':'mission','id':mid,'reason':'mandatory_control_state'}, {'type':'work_package','id':wp_id,'version':package_hash,'reason':'bounded_master_worker_contract'}]
                source_refs.extend({'type':'task','id':str(t.get('id')),'reason':'contract_task'} for t in tasks if t.get('id'))
                source_refs.extend({'type':'evidence','id':str((x.get('raw') or {}).get('evidence_id')),'reason':'prior_tool_result'} for x in executed if isinstance(x.get('raw'),dict) and (x.get('raw') or {}).get('evidence_id'))
                source_refs.extend({'type':'memory_projection','id':str(x.get('memory_id')),'version':x.get('updated'),'reason':'ranked_same_program_worker_memory'} for x in worker_memory.get('memories',[]) if x.get('memory_id'))
                context_bundle=self.context_builder.build(mid,'worker',conversation,source_refs=source_refs,package_id=wp_id,policy_version='target-only-v1')
                context_id=context_bundle['manifest']['context_id']
                worker_messages=context_bundle['messages']
                if iteration==1:
                    self.s.save_work_package(mid,wp_id,cycle,'executing',str(self.s.getkv(mid,'mission_plan',{}).get('goal','') or ''),package,package_hash,scope_revision_id,authorization_revision)
                await self.bus.emit(mid,'context.prepared',{'context_id':context_id,'cycle':cycle,'role':'worker','package_id':wp_id,'generation':context_bundle['manifest']['generation'],'payload_sha256':context_bundle['manifest']['payload_sha256'],'source_count':context_bundle['manifest']['source_count'],'redaction_count':context_bundle['manifest']['redaction_count'],'estimated_tokens':context_bundle['manifest']['estimated_tokens']})
            out=await self.model.complete(mid,worker_messages,role='worker',force_provider=provider,cycle=cycle,operation='worker_work_package',context_id=context_id)
            self.tools.current_model_request_id=getattr(self.model,'last_request_id',{}).get('worker')
            raw=self._extract_json(out) or ({'status':'blocked','decision_required':'Qwen3-14B Worker inference did not return a completion.'} if not out else {}); calls=raw.get('tool_calls',[]) if isinstance(raw,dict) else []; status=str(raw.get('status','completed')) if isinstance(raw,dict) else 'completed'
            if not isinstance(calls,list): calls=[]
            iteration_advisories=[str(x) for x in raw.get('suggestions_for_master',[]) if isinstance(x,(str,int,float))] if isinstance(raw.get('suggestions_for_master',[]),list) else []
            all_advisories.extend(iteration_advisories)
            valid=[]
            knowledge_calls=[]
            for call in calls:
                if not isinstance(call,dict): continue
                tid=str(call.get('task_id','')); tool=str(call.get('tool','')); task=next((x for x in tasks if x['id']==tid),None)
                args=call.get('args') if isinstance(call.get('args'),dict) else {}
                if tool=='knowledge.search':
                    if tid and not task:
                        await self.bus.emit(mid,'worker.call_rejected',{'task_id':tid,'tool':tool,'reason':'KNOWLEDGE_SEARCH_TASK_NOT_FOUND','cycle':cycle}); continue
                    knowledge_calls.append((tid,tool,args)); continue
                if not task:
                    await self.bus.emit(mid,'worker.call_rejected',{'task_id':tid,'tool':tool,'reason':'TASK_NOT_IN_WORK_PACKAGE','cycle':cycle}); continue
                target=task.get('target','')
                if tool=='network.http_get': args.setdefault('url',target)
                elif tool in {'network.dns','network.nmap','network.httpx','network.nuclei'}: args.setdefault('host',target)
                elif tool=='code.repo_discover': args.setdefault('repo',target)
                elif tool=='code.repo_scan': args.setdefault('path',target)
                elif tool=='code.repo_info': args.setdefault('repo',target)
                elif tool=='web.screenshot': args.setdefault('url',target)
                elif tool=='terminal.exec':
                    args.setdefault('command',''); args.setdefault('_bountypilot_target',target)
                elif tool.startswith(('burp.','hexstrike.')): args.setdefault('_bountypilot_target',target)
                # The Work Package, not Worker-supplied arguments, owns task
                # identity and target. This constrains destinations without
                # restricting command or tool names.
                args['_task_id']=tid
                args['_work_package_id']=wp_id
                args['_bountypilot_target']=target
                args['_bountypilot_contract_target']=target
                valid.append((tid,tool,args))
            if not valid and not knowledge_calls: break
            results=[]
            for tid,tool,args in knowledge_calls:
                q=str(args.get('query') or args.get('q') or '').strip()
                requested_tools=args.get('tools') if isinstance(args.get('tools'),list) else []
                docs=await self.tool_rag.asearch(q,tools=requested_tools,model=self.model,limit=int(os.getenv('WORKER_RAG_RESULTS','3') or 3),max_chars=int(os.getenv('WORKER_RAG_MAX_CHARS','3000') or 3000))
                res={'ok':True,'query':q,'results':docs}
                item={'task_id':tid or 'knowledge','tool':'knowledge.search','ok':True,'summary':f'Local tool knowledge returned {len(docs)} result(s).','raw':res}
                results.append(item)
                await self.bus.emit(mid,'worker.knowledge_result',{'cycle':cycle,'task_id':tid,'query':q,'result_count':len(docs),'mode':'on-demand','reason':str(args.get('reason') or 'worker-uncertainty')})
            for tid,tool,args in valid:
                res=await self.tools.call(mid,tool,args); item={'task_id':tid,'tool':tool,'ok':res.get('ok',False),'summary':self.tools.summary(res),'raw':res}; executed.append(item); results.append(item); await self.bus.emit(mid,'worker.tool_result',{'cycle':cycle,'task_id':tid,'tool':tool,'ok':item['ok'],'summary':item['summary']})
            conversation.append({'role':'assistant','content':json.dumps({'status':status,'tool_calls':[{'task_id':x[0],'tool':x[1],'args':x[2]} for x in valid] + [{'task_id':x[0],'tool':x[1],'args':x[2]} for x in knowledge_calls],'notes':raw.get('notes',''),'suggestions_for_master':iteration_advisories},ensure_ascii=False,default=str)})
            result_view=[]
            max_result_chars=int(os.getenv('LOCAL_WORKER_RESULT_MAX_CHARS','4000') or 4000)
            for item in results:
                raw_result=item.get('raw')
                raw_text=json.dumps(raw_result,ensure_ascii=False,default=str)
                if len(raw_text)>max_result_chars: raw_text=raw_text[:max_result_chars]+'…[RAW RESULT TRUNCATED FOR WORKER CONTEXT; AUTHORITATIVE COPY STORED BY BOUNTYPILOT]'
                result_view.append({'task_id':item['task_id'],'tool':item['tool'],'ok':item['ok'],'summary':item['summary'],'result':json.loads(raw_text) if raw_text[:1] in '[{' and not raw_text.endswith('…[RAW RESULT TRUNCATED FOR WORKER CONTEXT; AUTHORITATIVE COPY STORED BY BOUNTYPILOT]') else raw_text})
            conversation.append({'role':'user','content':json.dumps({'tool_results':result_view,'instruction':'Continue ONLY within the existing work package. Use these exact results. If complete, return completed with no tool_calls. If a strategic boundary or authorization ambiguity is reached, return decision_required.'},ensure_ascii=False,default=str)})
            if status in {'decision_required','blocked'}: break
        advisories=[]
        for x in all_advisories:
            if x not in advisories: advisories.append(x)
        raw['suggestions_for_master']=advisories
        self.s.setkv(mid,'last_worker_execution',{'cycle':cycle,'work_package_id':f'wp-{cycle}','status':raw.get('status','completed'),'execution_summary':raw.get('execution_summary',''),'notes':raw.get('notes',''),'tool_calls':len(executed),'results':[{'task_id':x['task_id'],'tool':x['tool'],'ok':x['ok'],'summary':x['summary']} for x in executed],'suggestions_for_master':advisories,'decision_required':raw.get('decision_required','')})
        self.memory.sync_worker_observation(mid,cycle,f'wp-{cycle}',raw.get('execution_summary',''),raw.get('notes',''),[{'task_id':x['task_id'],'tool':x['tool'],'ok':x['ok'],'summary':x['summary']} for x in executed],advisories,raw.get('decision_required',''))
        existing_advisories=self.s.getkv(mid,'worker_advisories',[]) or []
        self.s.setkv(mid,'worker_advisories',existing_advisories + [{'cycle':cycle,'work_package_id':f'wp-{cycle}','text':x} for x in advisories])
        for suggestion in advisories:
            await self.bus.emit(mid,'worker.suggestion',{'cycle':cycle,'work_package_id':f'wp-{cycle}','text':suggestion,'advisory_only':True})
        final_status=str(raw.get('status','completed'))
        unknown=any(bool((x.get('raw') or {}).get('outcome_unknown')) for x in executed if isinstance(x.get('raw'),dict))
        failed=any(not x.get('ok') for x in executed)
        persisted_state='unknown' if unknown else ('partial' if failed or final_status not in {'completed'} else 'completed')
        if not legacy_ephemeral:
            self.s.save_work_package(mid,wp_id,cycle,persisted_state,str(self.s.getkv(mid,'mission_plan',{}).get('goal','') or ''),package,package_hash,scope_revision_id,authorization_revision,{'worker_status':final_status,'tool_call_count':len(executed),'evidence_ids':[str((x.get('raw') or {}).get('evidence_id')) for x in executed if isinstance(x.get('raw'),dict) and (x.get('raw') or {}).get('evidence_id')],'decision_required':str(raw.get('decision_required','') or '')})
        await self.bus.emit(mid,'worker.report',{'cycle':cycle,'iterations':iteration,'task_count':len(tasks),'work_package_id':wp_id,'work_package_sha256':package_hash,'tool_calls':len(executed),'status':final_status,'notes':raw.get('notes',''),'execution_summary':raw.get('execution_summary',''),'suggestions_for_master':advisories,'decision_required':raw.get('decision_required',''),'master':'model-router','worker':'qwen3-14b'})
        await self.bus.emit(mid,'worker.finished',{'task_count':len(tasks),'work_package_id':wp_id,'work_package_sha256':package_hash,'provider':self.model.last_provider.get('worker',provider),'tool_calls':len(executed),'ok':bool(executed) and all(x['ok'] for x in executed) or (not executed and final_status=='completed'),'status':final_status,'decision_required':raw.get('decision_required',''),'iterations':iteration})
        return executed, raw
