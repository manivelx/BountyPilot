import asyncio,hashlib,json,os,re,shlex,socket,subprocess,time,shutil,signal,uuid
from pathlib import Path
import httpx
from .screenshot import capture as capture_screenshot
from .authorization import AuthorizationService
from .models import Evidence
from .domain import Observation
from .runtime import RuntimeUnavailable, build_terminal_invocation, runtime_configuration
from .context import redact_value
class ToolGateway:
    # Package mapping is deliberately separate from target authorization. A missing
    # executable creates an operator decision; Qwen never installs packages itself.
    INSTALL_PACKAGES={
        'nmap':'nmap','dig':'dnsutils','curl':'curl','rg':'ripgrep','git':'git',
        'nuclei':'nuclei','httpx':'httpx-toolkit','ffuf':'ffuf','gobuster':'gobuster',
        'feroxbuster':'feroxbuster','dirsearch':'dirsearch','sqlmap':'sqlmap',
        'nikto':'nikto','wpscan':'wpscan','subfinder':'subfinder','amass':'amass',
        'dnsx':'dnsx','naabu':'naabu','katana':'katana','dalfox':'dalfox',
        'arjun':'arjun','assetfinder':'assetfinder','hakrawler':'hakrawler',
        'qsreplace':'qsreplace','anew':'anew','uro':'uro','gf':'gf','semgrep':'semgrep',
        'gitleaks':'gitleaks','testssl.sh':'testssl.sh','trufflehog':'trufflehog','chromium':'chromium',
    }

    def __init__(self,policy,bus,store,integrations=None):
        self.policy=policy;self.bus=bus;self.store=store;self.integrations=integrations;self.authorization=AuthorizationService(store,policy,bus);self.timeout=int(os.getenv('TOOL_TIMEOUT','90'));self.enabled=os.getenv('ENABLE_KALI_TOOLS','true').lower()=='true';self.workspace=[os.path.expanduser(x.strip()) for x in os.getenv('WORKSPACE_ROOTS','/home/kali').split(',') if x.strip()]
        self.active={};self.partial_results={}
    def _safe(self,a):return {k:('[REDACTED]' if re.search(r'token|key|cookie|secret|password|authorization',k,re.I) else v) for k,v in a.items()}
    def preview(self,t,a):
        q=lambda k: shlex.quote(str(a.get(k,'')))
        m={
            'network.http_get':lambda:f"curl -i --max-time 20 {q('url')}",
            'network.dns':lambda:f"dig +short {q('host')}",
            'network.nmap':lambda:f"nmap -sV {q('host')}",
            'network.httpx':lambda:f"httpx -silent -u {q('host')}",
            'network.nuclei':lambda:f"nuclei -u {q('host')}",
            'code.repo_discover':lambda:"find <authorized-workspace-roots> -path '*/.git/config' -print",
            'code.repo_scan':lambda:f"rg --hidden --glob '!**/.git/**' '(sql|query|execute|render_template|subprocess|os\\.system)' {q('path')}",
            'code.repo_info':lambda:f"git -C {q('repo')} remote -v",
            'terminal.exec':lambda:f"/bin/bash -lc {q('command')}",
            'web.screenshot':lambda:f"browser-screenshot {q('url')}",
        }
        if t in m:return m[t]()
        if t.startswith(('burp.','hexstrike.')):
            target=a.get('url') or a.get('target_url') or a.get('host') or a.get('target') or a.get('domain') or ''
            return f'{t} {target}'.strip()
        return ''

    async def call(self,mid,tool,args):
        args=dict(args or {})
        if not self.store.get_mission(mid):
            scoped_ok, scoped_reason=self.policy.check(tool,args)
            reason=scoped_reason if not scoped_ok else 'MISSION_NOT_FOUND'
            await self.bus.emit(mid,'tool.policy',{'tool':tool,'allowed':False,'status':'requires_operator','reason':reason,'args':self._safe(args),'policy_version':'target-only'})
            return {'ok':False,'error':reason,'authorization_status':'requires_operator'}
        if self.store.getkv(mid,'stop_requested',False):
            return {'ok':False,'error':'MANUAL_STOP','cancelled':True,'termination_confirmed':True}
        if any(row['status']=='unknown' for row in self.store.execution_attempts(mid)):
            return {'ok':False,'error':'EXECUTION_OUTCOME_UNKNOWN','outcome_unknown':True}
        proposal_id=str((args or {}).get('_proposal_id',''))
        auth=await self.authorization.evaluate(mid,tool,args or {},proposal_id=proposal_id,action='execute')
        safe=self._safe(args or {})
        if tool=='terminal.exec':safe['command']='[REDACTED; retained in program-scoped execution evidence]'
        safe,_=redact_value(safe)
        await self.bus.emit(mid,'tool.policy',{'tool':tool,'allowed':auth['allowed'],'status':auth['status'],'reason':auth['reason'],'args':safe,'policy_version':'target-only'})
        if not auth['allowed']:
            return {'ok':False,'error':auth['reason'],'authorization_error':auth['reason'],'decision_id':auth['decision_id'],'reason':auth['reason'],'authorization_status':auth['status']}
        grant_id=auth.get('grant_id','')
        target=str((args or {}).get('_bountypilot_target') or (args or {}).get('target') or (args or {}).get('url') or (args or {}).get('host') or (args or {}).get('repo') or '')
        await self.policy.pace()
        if self.store.getkv(mid,'stop_requested',False):return {'ok':False,'error':'MANUAL_STOP','cancelled':True,'termination_confirmed':True}
        try:
            attempt=self.authorization.start_attempt(mid,tool,target=target,task_id=str(args.get('_task_id','')),grant_id=grant_id,args=args)
        except ValueError as exc:
            return {'ok':False,'error':str(exc),'authorization_error':str(exc),'authorization_status':'requires_operator'}
        cmd=self.preview(tool,args)
        if tool=='terminal.exec':
            cmd='direct-kali:/bin/bash -lc [REDACTED]'
        await self.bus.emit(mid,'tool.start',{'tool':tool,'args':safe,'terminal_command':cmd,'visibility':'operational','autonomous':True,'model_request_id':getattr(self,'current_model_request_id',None),'authorization_id':auth['decision_id'],'grant_id':grant_id,'execution_attempt_id':attempt.id});start=time.time()
        dispatch=None
        try:
            if self.store.getkv(mid,'stop_requested',False):
                out={'ok':False,'error':'MANUAL_STOP','cancelled':True,'termination_confirmed':True,'stdout':'','stderr':''}
                if tool=='terminal.exec':out['command']=args.get('command','')
            else:
                dispatch=asyncio.create_task(self._dispatch(mid,tool,args,attempt.id))
                self.active.setdefault(mid,set()).add(dispatch)
                out=await dispatch
        except asyncio.CancelledError:
            out=self.partial_results.pop((mid,attempt.id),None) or {'ok':False,'error':'CANCELLED_OUTCOME_UNKNOWN','cancelled':True,'outcome_unknown':True,'termination_confirmed':False,'stdout':'','stderr':''}
        except FileNotFoundError as e:
            missing=str(getattr(e,'filename', '') or tool).strip()
            req=self._request_install(mid,tool,missing)
            await self.bus.emit(mid,'tool.error',{'tool':tool,'model_request_id':getattr(self,'current_model_request_id',None),'error':f'TOOL_NOT_INSTALLED:{missing}','missing_binary':missing,'install_hint':'Operator approval is required before installation.','install_request_id':req['request_id'],'latency_ms':round((time.time()-start)*1000)})
            out={'ok':False,'error':f'TOOL_NOT_INSTALLED:{missing}','missing_binary':missing,'install_request_id':req['request_id'],'install_hint':'Operator approval is required before installation.'}
        except Exception as e:
            out={'ok':False,'error':str(e) or type(e).__name__,'outcome_unknown':True}
        finally:
            if dispatch:self.active.get(mid,set()).discard(dispatch)
        if not isinstance(out,dict):out={'ok':False,'error':'INVALID_TOOL_RESULT','outcome_unknown':True}
        if out.get('ok') is not True or out.get('returncode',0) not in (None,0):out['ok']=False
        out['execution_attempt_id']=attempt.id
        self.authorization.finish_attempt(attempt,out)
        raw=json.dumps(out,sort_keys=True,default=str)
        evidence=Evidence('tool-result',target,raw,hashlib.sha256(raw.encode()).hexdigest(),{
            'program_id':attempt.program_id,'mission_id':mid,'task_id':attempt.task_id,'tool':tool,
            'work_package_id':str(args.get('_work_package_id','')),'contract_target':str(args.get('_bountypilot_contract_target','')),
            'execution_attempt_id':attempt.id,'authorization_id':auth['decision_id'],'grant_id':grant_id,
            'status':attempt.status,'started_at':attempt.started_at,'finished_at':attempt.finished_at,
            'canonical_representation':'JSON, sorted keys, UTF-8'})
        self.store.save_evidence(mid,evidence)
        self.store.save_observation(Observation(attempt.program_id,mid,f'{tool}: {attempt.status}',source_ids=[evidence.id,attempt.id]))
        out['evidence_id']=evidence.id
        self.partial_results.pop((mid,attempt.id),None)
        await self.bus.emit(mid,'tool.finish',{'tool':tool,'ok':out['ok'],'status':attempt.status,'latency_ms':round((time.time()-start)*1000),'summary':self.summary(out),'model_request_id':getattr(self,'current_model_request_id',None),'execution_attempt_id':attempt.id,'evidence_id':evidence.id})
        await self.bus.emit(mid,'evidence.added',{'evidence_id':evidence.id,'task_id':attempt.task_id,'execution_attempt_id':attempt.id,'status':attempt.status})
        return out

    async def _dispatch(self,mid,tool,args,attempt_id=''):
        if tool=='network.http_get':return await self.http_get(args)
        if tool=='network.dns':return await self.dns(args)
        if tool=='code.repo_info':return await self.repo_info(args)
        if tool=='code.repo_discover':return await self.repo_discover(args)
        if tool=='code.repo_scan':return await self.repo_scan(args)
        if tool in {'network.nmap','network.httpx','network.nuclei'}:return await self.external(tool,args,mid)
        if tool=='terminal.exec':return await self.terminal_exec(args,mid,attempt_id)
        if tool=='web.screenshot':return await self.web_screenshot(mid,args)
        if tool.startswith(('burp.','hexstrike.')):return await self.external_mcp(mid,tool,args)
        return {'ok':False,'error':'UNKNOWN_TOOL'}

    def cancel_mission(self,mid):
        for task in tuple(self.active.get(mid,())):
            task.cancel()
    async def external_mcp(self,mid,tool,args):
        if not self.integrations:return {'ok':False,'error':'MCP_INTEGRATION_UNAVAILABLE'}
        await self.bus.emit(mid,'integration.tool.start',{'tool':tool,'args':self._safe(args),'integration':tool.split('.',1)[0],'model_request_id':getattr(self,'current_model_request_id',None)})
        try:
            remote_args={k:v for k,v in args.items() if k not in {'_bountypilot_target','_bountypilot_contract_target','_bountypilot_action','_work_package_id','_proposal_id','_task_id'}}
            out=await self.integrations.call_tool(tool,remote_args)
            await self.bus.emit(mid,'integration.tool.finish',{'tool':tool,'ok':out.get('ok') is True,'integration':tool.split('.',1)[0],'model_request_id':getattr(self,'current_model_request_id',None)})
            return out
        except Exception as e:
            await self.bus.emit(mid,'integration.tool.error',{'tool':tool,'error':str(e),'integration':tool.split('.',1)[0],'model_request_id':getattr(self,'current_model_request_id',None)})
            return {'ok':False,'error':str(e),'integration':tool.split('.',1)[0],'tool':tool,'outcome_unknown':True}

    async def http_get(self,a):
        async with httpx.AsyncClient(follow_redirects=False,timeout=min(float(a.get('timeout',20)),30),headers={'User-Agent':'BountyPilot/8.2'}) as c:r=await c.get(a['url']);return {'ok':True,'status':r.status_code,'headers':dict(r.headers),'content_type':r.headers.get('content-type',''),'body':r.text,'url':str(r.url)}
    async def dns(self,a):
        infos=await asyncio.get_running_loop().run_in_executor(None,socket.getaddrinfo,a['host'],None);return {'ok':True,'host':a['host'],'addresses':sorted({x[4][0] for x in infos})}
    async def repo_info(self,a):
        p=await asyncio.create_subprocess_exec('git','-C',a['repo'],'remote','-v',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**self._process_options())
        return await self._process_result(None,'code.repo_info',p,self.timeout)
    async def repo_discover(self,a):
        wanted=a['repo'].rstrip('/').lower();matches=[]
        for root in self.workspace:
            if not os.path.isdir(root):continue
            try:
                proc=await asyncio.create_subprocess_exec('find',root,'-type','f','-path','*/.git/config','-print',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**self._process_options())
                result=await self._process_result(None,'code.repo_discover',proc,self.timeout)
                if not result['ok']:return result
                out=result['stdout']
            except Exception:continue
            for line in out.splitlines():
                cfg=Path(line);repo=str(cfg.parent.parent);rem=await self._git_remote(repo)
                if rem and (rem.rstrip('/').lower()==wanted or rem.rstrip('/').lower().endswith(wanted.replace('https://',''))):matches.append({'path':repo,'remote':rem})
        return {'ok':True,'repo':a['repo'],'matches':matches}
    async def _git_remote(self,path):
        try:
            p=await asyncio.create_subprocess_exec('git','-C',path,'remote','get-url','origin',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**self._process_options())
            result=await self._process_result(None,'code.repo_info',p,10)
            if result.get('cancelled'):raise asyncio.CancelledError()
            return result['stdout'].strip() if result['ok'] else ''
        except Exception:return ''
    async def repo_scan(self,a):
        path=os.path.expanduser(a['path']);
        if not os.path.isdir(path):return {'ok':False,'error':'PATH_NOT_FOUND'}
        patterns=['sql','query','execute','render_template','subprocess','os.system','pickle','yaml.load']
        p=await asyncio.create_subprocess_exec('rg','-n','--hidden','--glob','!**/.git/**','|'.join(patterns),path,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**self._process_options())
        result=await self._process_result(None,'code.repo_scan',p,self.timeout)
        if p.returncode==1 and not result.get('error'):result.update(ok=True,returncode=0,process_returncode=1)
        return result

    @staticmethod
    def _process_options():
        return {'start_new_session':True} if os.name=='posix' else {}

    async def _terminate_process(self,proc):
        try:
            if os.name=='posix':os.killpg(proc.pid,signal.SIGTERM)
            elif proc.returncode is None:proc.terminate()
        except ProcessLookupError:pass
        try:
            await asyncio.wait_for(proc.wait(),3)
        except asyncio.TimeoutError:
            try:
                if os.name=='posix':os.killpg(proc.pid,signal.SIGKILL)
                else:proc.kill()
            except ProcessLookupError:pass
            await asyncio.wait_for(proc.wait(),3)
        # A shell may exit while children remain alive with stdout open.
        if os.name=='posix':
            try:os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        return proc.returncode is not None and os.name=='posix'

    async def _process_result(self,mid,tool,proc,timeout,command='',on_terminate=None):
        out,err,error,termination_confirmed=await self._stream_process(mid,tool,proc,timeout,command,on_terminate=on_terminate)
        result={'ok':not error and proc.returncode==0,'returncode':proc.returncode,'stdout':out,'stderr':err,'command':command}
        if error:
            result['error']=error
            result['cancelled']=error.startswith('CANCELLED')
            result['timed_out']=error.startswith('TIMEOUT')
            result['termination_confirmed']=termination_confirmed
            result['outcome_unknown']=not result['termination_confirmed']
        return result
    async def _stream_process(self,mid,tool,proc,timeout,command='',on_terminate=None):
        chunks=[]
        async def pump(stream,channel):
            while True:
                chunk=await stream.read(2048)
                if not chunk: break
                text=chunk.decode(errors='replace')
                chunks.append((channel,text))
                # Keep the execution stream useful without turning it into a raw log dump.
                if mid:
                    safe_text,_=redact_value(text[-4000:])
                    await self.bus.emit(mid,'tool.output',{'tool':tool,'channel':channel,'text':safe_text,'command':'[REDACTED]' if tool=='terminal.exec' else command})
        tasks=[asyncio.create_task(pump(proc.stdout,'stdout')),asyncio.create_task(pump(proc.stderr,'stderr'))]
        error=None
        termination_confirmed=False
        try:
            await asyncio.wait_for(proc.wait(),timeout)
        except (asyncio.TimeoutError,asyncio.CancelledError) as exc:
            error='TIMEOUT' if isinstance(exc,asyncio.TimeoutError) else 'CANCELLED'
            runtime_stopped=False
            if on_terminate:
                try:runtime_stopped=bool(await on_terminate())
                except (OSError,asyncio.TimeoutError,asyncio.CancelledError):runtime_stopped=False
            try:
                process_stopped=await self._terminate_process(proc)
                termination_confirmed=runtime_stopped or (on_terminate is None and process_stopped)
                if not termination_confirmed:error+='_OUTCOME_UNKNOWN'
            except (OSError,asyncio.TimeoutError):error+='_OUTCOME_UNKNOWN'
        try:
            await asyncio.wait_for(asyncio.gather(*tasks),3)
        except asyncio.TimeoutError:
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
        finally:
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
        out=''.join(x for ch,x in chunks if ch=='stdout'); err=''.join(x for ch,x in chunks if ch=='stderr')
        return out,err,error,termination_confirmed

    async def external(self,t,a,mid=None):
        if not self.enabled:return {'ok':False,'error':'KALI_TOOLS_DISABLED'}
        b={'network.nmap':'nmap','network.httpx':'httpx','network.nuclei':'nuclei'}[t];args=[b]
        if t=='network.nmap':args+=['-sV',a['host']]
        elif t=='network.httpx':args+=['-silent','-u',a['host']]
        else:args+=['-u',a['host']]
        command=' '.join(map(shlex.quote,args))
        p=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**self._process_options())
        return await self._process_result(mid,t,p,self.timeout,command)

    def _request_install(self,mid,tool,missing):
        import uuid
        binary=Path(str(missing)).name or str(missing)
        package=self.INSTALL_PACKAGES.get(binary)
        rows=self.store.getkv(mid,'tool_install_requests',[]) or []
        existing=next((x for x in rows if x.get('status')=='pending' and x.get('missing_binary')==binary),None)
        if existing:return existing
        req={'request_id':'install-'+uuid.uuid4().hex[:12],'tool':tool,'missing_binary':binary,'package':package,'status':'pending','created':time.time(),'resolved_at':None,'operator_action':None}
        rows.append(req);self.store.setkv(mid,'tool_install_requests',rows[-100:])
        asyncio.create_task(self.bus.emit(mid,'tool.install_requested',req))
        return req

    async def resolve_install(self,mid,request_id,action):
        rows=self.store.getkv(mid,'tool_install_requests',[]) or []
        req=next((x for x in rows if x.get('request_id')==request_id),None)
        if not req:return {'ok':False,'error':'INSTALL_REQUEST_NOT_FOUND'}
        if req.get('status')!='pending':return {'ok':False,'error':'INSTALL_REQUEST_ALREADY_RESOLVED','request':req}
        action=str(action).lower().strip()
        if action not in {'approve','reject'}:return {'ok':False,'error':'INVALID_INSTALL_ACTION'}
        req['operator_action']=action;req['resolved_at']=time.time()
        if action=='reject':
            req['status']='rejected';self.store.setkv(mid,'tool_install_requests',rows[-100:]);await self.bus.emit(mid,'tool.install_resolved',req);return {'ok':True,'request':req,'resumed':False}
        package=req.get('package')
        if not package:
            req['status']='manual_required';self.store.setkv(mid,'tool_install_requests',rows[-100:]);await self.bus.emit(mid,'tool.install_resolved',req);return {'ok':False,'error':'PACKAGE_MAPPING_UNAVAILABLE','request':req}
        req['status']='installing';self.store.setkv(mid,'tool_install_requests',rows[-100:]);await self.bus.emit(mid,'tool.install_started',req)
        command=['apt-get','install','-y',package]
        if os.geteuid()!=0: command=['sudo','-n']+command
        try:
            proc=await asyncio.create_subprocess_exec(*command,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            out,err=await asyncio.wait_for(proc.communicate(),self.timeout)
            req['stdout_tail']=out.decode(errors='replace')[-2000:];req['stderr_tail']=err.decode(errors='replace')[-2000:]
            req['verified']=bool(shutil.which(req['missing_binary']))
            req['status']='installed' if proc.returncode==0 and req['verified'] else 'failed'
        except Exception as e:
            req['error']=str(e);req['verified']=bool(shutil.which(req['missing_binary']));req['status']='installed' if req['verified'] else 'failed'
        self.store.setkv(mid,'tool_install_requests',rows[-100:]);await self.bus.emit(mid,'tool.install_resolved',req)
        return {'ok':req['status']=='installed','request':req,'resumed':False}

    async def _runtime_unavailable(self,mid,command,reason,detail='',stdout='',stderr=''):
        result={'ok':False,'error':'DIRECT_RUNTIME_UNAVAILABLE','runtime_unavailable':True,'reason':reason,
                'detail':detail,'command':command,'stdout':stdout,'stderr':stderr or detail,
                'returncode':None,'termination_confirmed':True}
        if mid:
            await self.bus.emit(mid,'runtime.unavailable',{'code':'DIRECT_RUNTIME_UNAVAILABLE','reason':reason,'detail':detail,'tool':'terminal.exec'})
            await self.bus.emit(mid,'tool.error',{'tool':'terminal.exec','error':'DIRECT_RUNTIME_UNAVAILABLE','reason':reason,'detail':detail})
        return result

    async def terminal_exec(self,a,mid=None,attempt_id=''):
        command=a.get('command','')
        if not isinstance(command,str):return {'ok':False,'error':'INVALID_COMMAND','command':str(command),'stdout':'','stderr':''}
        if not command.strip():return {'ok':False,'error':'EMPTY_COMMAND','command':command,'stdout':'','stderr':''}
        mission=self.store.get_mission(mid) if mid else None
        program_id=(mission['program_id'] if mission and 'program_id' in mission.keys() else None) if mission else None
        if not program_id:
            return await self._runtime_unavailable(mid,command,'PROGRAM_ID_REQUIRED','The mission has no authoritative program_id.')
        try:
            roots=self.workspace
            invocation=build_terminal_invocation(program_id,command,workspace_roots=roots)
        except asyncio.CancelledError:
            result={'ok':False,'error':'CANCELLED','cancelled':True,'termination_confirmed':True,'command':command,'stdout':'','stderr':''}
            if attempt_id:self.partial_results[(mid,attempt_id)]=result
            return result
        except RuntimeUnavailable as exc:
            return await self._runtime_unavailable(mid,command,exc.reason,exc.detail)
        except (FileNotFoundError,OSError) as exc:
            return await self._runtime_unavailable(mid,command,'DIRECT_SHELL_START_FAILED',str(exc))
        if mid:
            await self.bus.emit(mid,'runtime.authorization_notice',{'tool':'terminal.exec','execution_mode':invocation.execution_mode,'working_directory':str(invocation.working_directory),'message':invocation.authorization_notice})
        try:
            proc=await asyncio.create_subprocess_exec(*invocation.argv,cwd=str(invocation.working_directory),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**self._process_options())
            result=await self._process_result(mid,'terminal.exec',proc,self.timeout,command)
        except asyncio.CancelledError:
            result={'ok':False,'error':'CANCELLED_OUTCOME_UNKNOWN','cancelled':True,'outcome_unknown':True,'termination_confirmed':False,'command':command,'stdout':'','stderr':''}
        except (FileNotFoundError,OSError) as exc:
            result=await self._runtime_unavailable(mid,command,'DIRECT_SHELL_START_FAILED',str(exc))
        if attempt_id:self.partial_results[(mid,attempt_id)]=result
        return result

    async def web_screenshot(self,mid,a):
        url=a.get('url','')
        if not url:return {'ok':False,'error':'URL_REQUIRED'}
        chromium=shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
        if not chromium:
            req=self._request_install(mid,'web.screenshot','chromium')
            return {'ok':False,'error':'TOOL_NOT_INSTALLED:chromium','missing_binary':'chromium','install_request_id':req['request_id'],'install_hint':'Operator approval is required before installing Chromium.'}
        out=Path('data')/'reports'/mid/'evidence'/'screenshots'/(hashlib.sha256(url.encode()).hexdigest()[:16]+'-'+uuid.uuid4().hex[:12]+'.png')
        return await capture_screenshot(url,out,int(a.get('timeout_ms',20000)))

    def catalog(self):
        specs=[
            ('network.http_get','web','Fetch an HTTP(S) URL without following redirects.',None),
            ('network.dns','network','Resolve a hostname.','dig'),
            ('network.nmap','network','Service/version inventory for a host.','nmap'),
            ('network.httpx','web','Probe an HTTP target.','httpx'),
            ('network.nuclei','web','Baseline vulnerability templates for an HTTP target.','nuclei'),
            ('code.repo_discover','code','Find a locally checked-out repository matching a stored remote.','find'),
            ('code.repo_scan','code','Run bounded static pattern inspection on a local code path.','rg'),
            ('code.repo_info','code','Read Git remote metadata from a local repository.','git'),
            ('terminal.exec','system','Run an arbitrary shell command unchanged directly on the current Kali environment. Target authorization applies to external effects.','bash'),
        ]
        out=[]
        for tool,kind,description,binary in specs:
            if tool=='terminal.exec':
                runtime=runtime_configuration(); available=bool(runtime['configured'])
                status='READY' if available else 'DIRECT_RUNTIME_UNAVAILABLE'
                install_hint=str(runtime['detail'])
            else:
                available=True if binary is None else bool(shutil.which(binary))
                status='READY' if available else 'MISSING'
                install_hint=f'Install or expose {binary} on Kali, then refresh tool state.' if binary and not available else ''
            out.append({'tool':tool,'kind':kind,'description':description,'binary':binary,'available':available,'status':status,'install_hint':install_hint})
        # Playwright is a Python package, not a CLI binary. The old catalog used
        # shutil.which("playwright"), which incorrectly marked screenshots MISSING
        # even when the Python package was installed. A real screenshot runtime
        # also needs a Chromium executable.
        try:
            import playwright.async_api  # noqa: F401
            playwright_ok=True
        except Exception:
            playwright_ok=False
        chromium=shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
        screenshot_ok=playwright_ok and bool(chromium)
        out.append({'tool':'web.screenshot','kind':'web','description':'Capture a screenshot of a web URL.','binary':'chromium','available':screenshot_ok,'status':'READY' if screenshot_ok else 'MISSING','install_hint':('Install Chromium on Kali, then refresh tool state.' if playwright_ok and not chromium else 'Install the Playwright Python package and Chromium, then refresh tool state.')})
        if self.integrations and hasattr(self.integrations,'tool_catalog'):
            out.extend(self.integrations.tool_catalog())
        return out

    def summary(self,o):return {'status':o.get('status'),'url':o.get('url'),'body_len':len(o.get('body','')),'stdout_len':len(o.get('stdout','')),'returncode':o.get('returncode'),'addresses':o.get('addresses'),'matches':o.get('matches'),'error':o.get('error')}
