import asyncio, os, re, time, uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit
import httpx
from .local_agents import catalog, BY_NAME

# Process-local capability verification cache. Health checks are cheap; explicit
# inference tests are what promote a model provider to READY.
_PROVIDER_VERIFIED = {}
_PROVIDER_SUCCESS = {}


def _visible_text(value):
    """Assistant output only; providers' hidden reasoning is never a fallback."""
    if not isinstance(value, str):
        return ''
    return re.sub(r'<(think|analysis|reasoning)\b[^>]*>.*?(?:</\1\s*>|$)', '', value, flags=re.I | re.S).strip()


def _public_metadata(value):
    # Provider metadata is untrusted. Copy an explicit operational schema rather
    # than allowing new SDK fields to become persisted reasoning by accident.
    keys={'prompt_tokens','completion_tokens','total_tokens','input_tokens','output_tokens','cached_tokens','reasoning_tokens','prompt_tokens_details','completion_tokens_details','input_tokens_details','output_tokens_details','mode','source','decision','session_id','latency_ms','attempts','model','result','status','provider','model_router_details','session_affinity','routing_trace'}
    if isinstance(value,dict):
        return {key:_public_metadata(item) for key,item in value.items() if key in keys}
    if isinstance(value,list):
        return [_public_metadata(item) for item in value[:50]]
    if isinstance(value,(str,int,float,bool)) or value is None:
        return value[:300] if isinstance(value,str) else value
    return None

class ModelGateway:
    """Provider-neutral chat gateway with Azure Foundry/OpenAI-compatible support.

    Azure has two common endpoint styles in current Foundry deployments. The gateway
    supports both and can be forced with AZURE_API_STYLE=deployment or v1.
    """
    def __init__(self,bus):
        self.bus=bus
        self.local_url=os.getenv('LOCAL_MODEL_URL','http://127.0.0.1:1234/v1/chat/completions')
        self.local_model=os.getenv('LOCAL_MODEL','qwen/qwen3-14b')
        self.router_url=os.getenv('MODEL_ROUTER_URL','').strip()
        self.router_url_source='MODEL_ROUTER_URL'
        self.router_model=(os.getenv('AZURE_DEPLOYMENT') or os.getenv('MODEL_ROUTER_MODEL') or 'model-router').strip()
        # Azure resource endpoint uses its Azure resource key. The optional
        # MODEL_ROUTER_API_KEY belongs only to the legacy/project endpoint.
        self.azure_key=os.getenv('AZURE_API_KEY','').strip()
        self.project_key=os.getenv('MODEL_ROUTER_API_KEY','').strip()
        self.local_key=os.getenv('LOCAL_MODEL_API_KEY','').strip()
        self.azure_endpoint=os.getenv('AZURE_ENDPOINT','').rstrip('/')
        self.azure_router_version=os.getenv('AZURE_ROUTER_VERSION','2025-11-18').strip()
        self.azure_version=os.getenv('AZURE_API_VERSION','2024-10-21').strip()
        self.azure_style=os.getenv('AZURE_API_STYLE','auto').strip().lower()
        self.timeout=float(os.getenv('MODEL_TIMEOUT','180'))
        self.max_retries=max(0,int(os.getenv('MODEL_MAX_RETRIES','2')))
        self.local_enabled=os.getenv('LOCAL_MODELS_ENABLED','false').lower()=='true'
        self.roles=['worker','master']
        self._locks={}
        self._embedding_lock=asyncio.Lock()
        self.embedding_timeout=float(os.getenv('MEMORY_EMBEDDING_TIMEOUT','6'))
        self.embedding_failure_cooldown=float(os.getenv('MEMORY_EMBEDDING_FAILURE_COOLDOWN','30'))
        self._embedding_unavailable_until=0.0
        self.embedding_url=os.getenv('MEMORY_EMBEDDING_URL','').strip()
        self.embedding_model=os.getenv('MEMORY_EMBEDDING_MODEL','text-embedding-nomic-embed-text-v1.5').strip()
        # SQLite/FTS5 is the deterministic default. Embeddings are an opt-in
        # accelerator after a measured retrieval need, never a dependency.
        self.embedding_enabled=os.getenv('MEMORY_EMBEDDING_ENABLED','true').lower()=='true'
        self._health_lock=asyncio.Lock()
        self._local_instance_cache=None
        self._local_instance_cache_ts=0.0
        self.local_instance_cache_seconds=float(os.getenv('LOCAL_INSTANCE_CACHE_SECONDS','3'))
        # Native LM Studio v1 model-management API. BountyPilot deliberately does
        # not JIT-load through /v1/chat/completions: it must reuse an already loaded
        # Worker instance and refuse ambiguous multi-instance state.
        self.local_management_url=os.getenv('LOCAL_MODEL_MANAGEMENT_URL','').strip().rstrip('/')
        if not self.local_management_url:
            parts=urlsplit(self.local_url)
            if parts.scheme and parts.netloc:
                self.local_management_url=f'{parts.scheme}://{parts.netloc}/api/v1'
        # Actual provider used for the most recent request, keyed by specialist role.
        # This lets the UI/event stream distinguish requested local execution from an Azure fallback.
        self.last_provider={}
        self.last_request_id={}
        self.cancelled_missions=set()
        self.last_error={}
        self.last_response={}
        self._health_cache=None
        self._health_cache_ts=0.0
        self.health_cache_seconds=max(0,float(os.getenv('HEALTH_CACHE_SECONDS','15')))
        # This bounds connection + model dispatch latency, not generation
        # volume - the verify completion is now only ~48 tokens with thinking
        # disabled, so once generation starts it finishes quickly regardless
        # of this value. A local instance reached across a VM NAT hop, or
        # woken from idle, can legitimately take longer than a few seconds to
        # start responding; 8s was tight enough to misreport a real, working
        # instance as unreachable.
        self.verify_timeout=float(os.getenv('MODEL_VERIFY_TIMEOUT','20'))
        # 512 was sized to survive Qwen3 spending the whole budget on hidden
        # reasoning before an empty response. test_local() now sends
        # chat_template_kwargs.enable_thinking=False, so the verify completion
        # is just "OK" - a few tokens, not hundreds - and the model answers
        # faster too, since it is not generating a reasoning pass at all. This
        # only bounds the lightweight verify probe; it is never used by the
        # real Worker/Master inference path (chat()), so mission throughput is
        # unaffected either way.
        self.verify_max_tokens=int(os.getenv('MODEL_VERIFY_MAX_TOKENS','48'))
        self.router_session_affinity=os.getenv('MODEL_ROUTER_SESSION_AFFINITY','true').lower()=='true'

    def cancel(self,mid):
        self.cancelled_missions.add(mid)

    def clear_cancel(self,mid):
        self.cancelled_missions.discard(mid)

    def azure_mode(self):
        if self.azure_style in {'deployment','v1'}: return self.azure_style
        if '/openai/v1' in self.azure_endpoint or '.services.ai.azure.com' in self.azure_endpoint: return 'v1'
        return 'deployment'

    def router_endpoint(self):
        # AZURE_ENDPOINT is the canonical Master inference endpoint.
        # MODEL_ROUTER_URL is retained as a compatibility/project endpoint and
        # is used only when AZURE_ENDPOINT is empty.
        if self.azure_endpoint:
            if self.azure_mode()=='v1':
                base=self.azure_endpoint.rstrip('/')
                return base if base.endswith('/chat/completions') else base + '/chat/completions' if base.endswith('/openai/v1') else base + '/openai/v1/chat/completions'
            return f'{self.azure_endpoint}/openai/deployments/{self.router_model}/chat/completions?api-version={self.azure_version or "2024-10-21"}'
        if self.router_url:
            return self.router_url
        return ''

    def provider_config(self,provider):
        if provider=='local':
            h={'content-type':'application/json'}
            if self.local_key:h['authorization']='Bearer '+self.local_key
            return self.local_url,self.local_model,h
        headers={'content-type':'application/json'}
        if self.azure_endpoint:
            if self.azure_key:headers['api-key']=self.azure_key
        elif self.project_key:
            headers['authorization']='Bearer '+self.project_key
        return self.router_endpoint(),self.router_model,headers

    def _messages(self,messages):
        # BountyPilot deliberately does not impose a context-character cap.
        # The provider remains responsible for its own context window.
        return [{'role':m.get('role','user'),'content':str(m.get('content',''))} for m in messages]

    async def embed(self, mid, texts, cycle=None):
        """Generate memory embeddings through LM Studio's OpenAI-compatible embedding endpoint.
        Failure is non-fatal: BountyPilot can fall back to FTS5/metadata retrieval."""
        if not self.embedding_enabled or time.time() < self._embedding_unavailable_until:
            return []
        if isinstance(texts,str): texts=[texts]
        texts=[str(x) for x in texts if str(x).strip()]
        if not texts: return []
        url=self.embedding_url or self.local_url.rsplit('/chat/completions',1)[0]+'/embeddings'
        headers={'content-type':'application/json'}
        if self.local_key: headers['authorization']='Bearer '+self.local_key
        payload={'model':self.embedding_model,'input':texts}
        async with self._embedding_lock:
            try:
                start=time.time()
                async with httpx.AsyncClient(timeout=self.embedding_timeout) as c:
                    r=await c.post(url,headers=headers,json=payload)
                if not r.is_success:
                    await self.bus.emit(mid,'memory.embedding.error',{'status':r.status_code,'model':self.embedding_model,'cycle':cycle,'detail':f'EMBEDDING_HTTP_{r.status_code}'})
                    return []
                body=r.json(); data=body.get('data',[]) if isinstance(body,dict) else []
                vectors=[x.get('embedding',[]) for x in data if isinstance(x,dict) and isinstance(x.get('embedding'),list)]
                await self.bus.emit(mid,'memory.embedding.finish',{'model':self.embedding_model,'count':len(vectors),'latency_ms':round((time.time()-start)*1000,1),'cycle':cycle})
                if vectors:
                    self._embedding_unavailable_until=0.0
                else:
                    self._embedding_unavailable_until=time.time()+self.embedding_failure_cooldown
                return vectors
            except Exception as exc:
                self._embedding_unavailable_until=time.time()+self.embedding_failure_cooldown
                await self.bus.emit(mid,'memory.embedding.error',{'model':self.embedding_model,'cycle':cycle,'detail':type(exc).__name__})
                return []

    def _verification(self,provider,ok):
        url,model,_=self.provider_config(provider)
        if ok:
            stamp=datetime.now(timezone.utc).isoformat()
            _PROVIDER_VERIFIED[(url,model)]=stamp
            _PROVIDER_SUCCESS[(url,model)]=stamp
        else:_PROVIDER_VERIFIED.pop((url,model),None)
        self._health_cache=None; self._health_cache_ts=0.0

    async def _retry_wait(self,mid,seconds):
        # STOP remains responsive even while a provider asks us to back off.
        remaining=min(30,max(0,seconds))
        while remaining>0 and mid not in self.cancelled_missions:
            step=min(.25,remaining)
            await asyncio.sleep(step)
            remaining-=step

    @staticmethod
    def _probe_response(body,text):
        if not isinstance(body,dict):return {}
        return {'id':body.get('id'),'model':body.get('model'),'status':body.get('status'),'usage':_public_metadata(body.get('usage') or {}),'choices':[{'message':{'role':'assistant','content':text}}]}

    async def complete(self,mid,messages,role='router',force_provider=None,cycle=None,operation='inference',session_id=None,context_id=None):
        # Role ownership is fixed by BountyPilot's architecture.  A per-call
        # provider override can never replace Model Router as MASTER or route
        # Qwen WORKER work to a cloud provider.
        if role == 'master':
            provider = 'router'
        elif role == 'worker':
            provider = 'local'
        else:
            provider = force_provider or 'router'
        self.last_provider[role]=provider
        url,model,headers=self.provider_config(provider)
        if not url:
            await self.bus.emit(mid,'model.skipped',{'role':role,'provider':provider,'reason':'not_configured','context_id':context_id});return ''
        messages_full=self._messages(messages)
        payload={'model':model,'messages':messages_full}
        if provider=='local':
            payload['temperature']=float(os.getenv('LOCAL_MODEL_TEMPERATURE','0.25'))
            # Qwen runs locally; output tokens are not an Azure billing concern, but
            # bounding the Worker response prevents unnecessary 8K-context pressure.
            max_tokens=int(os.getenv('LOCAL_MODEL_MAX_TOKENS','1024') or 1024)
            if max_tokens>0: payload['max_tokens']=max_tokens
        else:
            # Chat Completions is stateless. The application still sends the relevant
            # history on every request. Session affinity is only a best-effort routing
            # hint so related Master turns can prefer the same eligible underlying model
            # and improve prompt-cache reuse; it does NOT provide model memory.
            if self.router_session_affinity and role=='master':
                sid=session_id or f'bp-master-{mid}'
                payload['routing_config']={'session_affinity':{'mode':'sticky','session_id':sid}}
                headers['Foundry-Features']='ModelRouterControls=V1Preview'
            # Model Router may select reasoning models. Do not send sampling
            # parameters that are unsupported by the selected underlying model.
            effort=os.getenv('MASTER_REASONING_EFFORT','').strip()
            if effort: payload['reasoning_effort']=effort
        start=time.time(); context_chars=sum(len(x['content']) for x in messages_full); request_id=f"req-{uuid.uuid4().hex[:16]}"; self.last_request_id[role]=request_id; await self.bus.emit(mid,'model.start',{'request_id':request_id,'provider':provider,'role':role,'model':model,'message_count':len(messages_full),'context_chars':context_chars,'context_id':context_id,'cycle':cycle,'operation':operation})
        lock=self._locks.setdefault(provider,asyncio.Lock())
        async with lock:
            if provider=='local':
                local_state=await self._local_loaded_instance()
                if not local_state.get('ok'):
                    reason=local_state.get('error','LOCAL_MODEL_UNAVAILABLE')
                    self.last_error[role]=reason
                    await self.bus.emit(mid,'worker.blocked',{'role':role,'provider':'local','reason':reason,'loaded_instances':len(local_state.get('loaded_instances',[])),'model':local_state.get('model_key',self.local_model)})
                    self.last_provider[role]='unavailable'
                    return ''
                model=local_state['instance_id']
                payload['model']=model
                await self.bus.emit(mid,'worker.instance.selected',{'model_key':local_state.get('model_key',self.local_model),'instance_id':model,'loaded_instances':1,'config':(local_state.get('loaded_instances') or [{}])[0].get('config',{})})
            retry=0
            while True:
                if mid in self.cancelled_missions:
                    await self.bus.emit(mid,'model.cancelled',{'request_id':request_id,'provider':provider,'role':role})
                    return ''
                try:
                    async with httpx.AsyncClient(timeout=self.timeout) as c:r=await c.post(url,json=payload,headers=headers)
                    if r.status_code==429:
                        raw=r.headers.get('retry-after-ms')
                        try: wait=float(raw)/1000 if raw else float(r.headers.get('retry-after','2'))
                        except Exception: wait=2
                        wait=min(30,max(wait,1))
                        retry+=1
                        self.last_error[role]=f'RATE_LIMITED status=429 attempt={retry}'
                        self._verification(provider,False)
                        if retry>self.max_retries:
                            raise RuntimeError('MODEL_RETRY_LIMIT_EXCEEDED')
                        await self.bus.emit(mid,'model.rate_limited',{'request_id':request_id,'provider':provider,'role':role,'attempt':retry,'retry_after':wait,'remaining_tokens':r.headers.get('x-ratelimit-remaining-tokens'),'remaining_requests':r.headers.get('x-ratelimit-remaining-requests'),'cycle':cycle,'operation':operation})
                        await self._retry_wait(mid,wait);continue
                    if r.status_code>=500:
                        retry+=1
                        try:retry_after=float(r.headers.get('retry-after','0') or 0)
                        except (TypeError,ValueError):retry_after=0
                        wait=min(30,max(2.0,retry_after,2.0**min(retry,5)))
                        self.last_error[role]=f'RETRYABLE_SERVER_ERROR status={r.status_code} attempt={retry}'
                        self._verification(provider,False)
                        if retry>self.max_retries:
                            raise RuntimeError('MODEL_RETRY_LIMIT_EXCEEDED')
                        await self.bus.emit(mid,'model.retry',{'request_id':request_id,'provider':provider,'role':role,'attempt':retry,'status':r.status_code,'retry_after':wait,'cycle':cycle,'operation':operation})
                        await self._retry_wait(mid,wait);continue
                    if 400 <= r.status_code < 500:
                        labels={401:'AUTHENTICATION_ERROR',403:'AUTHORIZATION_ERROR',404:'ENDPOINT_NOT_FOUND'}
                        code=labels.get(r.status_code,'CLIENT_ERROR')
                        # The provider's own error body (Azure's "invalid subscription
                        # key or wrong API endpoint" style messages, for example) is
                        # what actually tells the operator what to fix; previously
                        # `body` was always the empty string here, so this detail
                        # never appeared and every 4xx looked like a bare status code.
                        try:
                            err_json=r.json()
                            body=((err_json.get('error') or {}).get('message') if isinstance(err_json,dict) else None) or str(err_json)[:300]
                        except Exception:
                            body=r.text[:300]
                        detail=f'{code} status={r.status_code}'
                        if body: detail += f' - {body}'
                        self.last_error[role]=detail
                        self._verification(provider,False)
                        await self.bus.emit(mid,'model.error',{'request_id':request_id,'provider':provider,'role':role,'error':detail,'status':r.status_code,'body_preview':body,'cycle':cycle,'operation':operation})
                        self.last_provider[role]='unavailable'
                        return ''
                    r.raise_for_status();data=r.json()
                    choice=(data.get('choices') or [{}])[0] or {}; message=choice.get('message') or {}; text=message.get('content') or ''; usage=data.get('usage') or {}; finish_reason=choice.get('finish_reason'); served=data.get('model'); provider_request_id=r.headers.get('x-request-id') or r.headers.get('x-ms-request-id') or r.headers.get('request-id'); response_id=data.get('id'); selection=data.get('model_selection_details') or {}; router_details=selection.get('model_router_details') if isinstance(selection,dict) else {}; router_details=router_details if isinstance(router_details,dict) else {}; affinity=router_details.get('session_affinity') if isinstance(router_details,dict) else None; routing_trace=router_details.get('routing_trace') if isinstance(router_details,dict) else None
                    text=_visible_text(text)
                    usage=_public_metadata(usage); selection=_public_metadata(selection); affinity=_public_metadata(affinity); routing_trace=_public_metadata(routing_trace)
                    self._verification(provider,bool(text))
                    self.last_response[role]={'provider':provider,'model':model,'served_model':served,'finish_reason':finish_reason,'usage':usage,'status':r.status_code,'model_selection_details':selection,'session_affinity':affinity,'routing_trace':routing_trace,'provider_request_id':provider_request_id,'response_id':response_id}
                    self.last_error.pop(role,None)
                    await self.bus.emit(mid,'model.finish',{'request_id':request_id,'provider':provider,'role':role,'model':model,'served_model':served,'latency_ms':round((time.time()-start)*1000),'chars':len(text),'finish_reason':finish_reason,'usage':usage,'response_present':bool(text),'context_chars':context_chars,'context_id':context_id,'cycle':cycle,'operation':operation,'session_affinity':affinity,'routing_trace':routing_trace,'routing_mode':router_details.get('mode') if isinstance(router_details,dict) else None,'provider_request_id':provider_request_id,'response_id':response_id})
                    if not text:
                        reason=f'EMPTY_MODEL_CONTENT finish_reason={finish_reason or "unknown"} status={r.status_code}'
                        self.last_error[role]=reason
                    return text
                except (httpx.TimeoutException,httpx.NetworkError) as e:
                    retry+=1; wait=min(30,2.0**min(retry,5)); self.last_error[role]=f'NETWORK_RETRY attempt={retry}: {type(e).__name__}'
                    self._verification(provider,False)
                    if retry>self.max_retries:
                        self.last_provider[role]='unavailable'
                        await self.bus.emit(mid,'model.error',{'request_id':request_id,'provider':provider,'role':role,'error':'MODEL_RETRY_LIMIT_EXCEEDED','attempts':retry,'cycle':cycle,'operation':operation})
                        return ''
                    await self.bus.emit(mid,'model.retry',{'request_id':request_id,'provider':provider,'role':role,'attempt':retry,'error':type(e).__name__,'retry_after':wait,'cycle':cycle,'operation':operation})
                    await self._retry_wait(mid,wait);continue
                except Exception as e:
                    status=getattr(locals().get('r',None),'status_code',None); body=''
                    detail=f'MODEL_ERROR status={status or "unknown"}: {"MODEL_RETRY_LIMIT_EXCEEDED" if str(e)=="MODEL_RETRY_LIMIT_EXCEEDED" else type(e).__name__}'
                    self.last_error[role]=detail
                    self._verification(provider,False)
                    await self.bus.emit(mid,'model.error',{'request_id':request_id,'provider':provider,'role':role,'error':detail,'status':status,'cycle':cycle,'operation':operation})
                    if provider=='local' and role=='worker':
                        await self.bus.emit(mid,'worker.blocked',{'role':role,'provider':'local','reason':detail})
                        self.last_provider[role]='unavailable'
                        return ''
                    self.last_provider[role]='unavailable'
                    return ''
        return ''

    def _local_headers(self):
        h={'content-type':'application/json'}
        if self.local_key:h['authorization']='Bearer '+self.local_key
        return h

    def _local_model_matches(self, item):
        configured=self.local_model.strip().lower()
        key=str(item.get('key','')).strip().lower()
        if key == configured:
            return True
        return key.rsplit('/',1)[-1] == configured.rsplit('/',1)[-1]

    async def _local_loaded_instance(self, force=False):
        """Return the one explicitly loaded LM Studio Worker instance.

        This is intentionally a guard, not a loader. OpenAI-compatible inference can
        JIT-load a model when LM Studio JIT is enabled. BountyPilot must not trigger
        that implicitly because it can create a second Qwen instance. If exactly one
        instance is already loaded, use its instance identifier for inference. If
        zero or multiple instances exist, block and report the concrete state.
        """
        now=time.time()
        if not force and self._local_instance_cache is not None and now-self._local_instance_cache_ts < self.local_instance_cache_seconds:
            return self._local_instance_cache
        if not self.local_management_url:
            result={'ok':False,'error':'LOCAL_MODEL_MANAGEMENT_ENDPOINT_UNAVAILABLE','loaded_instances':[]}
            self._local_instance_cache=result; self._local_instance_cache_ts=now
            return result
        try:
            async with httpx.AsyncClient(timeout=4) as c:
                r=await c.get(self.local_management_url+'/models',headers=self._local_headers())
            body=r.json() if 'json' in r.headers.get('content-type','') else {}
            if not r.is_success:
                result={'ok':False,'error':f'LOCAL_MODEL_MANAGEMENT_HTTP_{r.status_code}','status':r.status_code,'loaded_instances':[]}
            else:
                models=body.get('models',[]) if isinstance(body,dict) else []
                target=next((m for m in models if isinstance(m,dict) and self._local_model_matches(m)),None)
                if target is None:
                    result={'ok':False,'error':'LOCAL_MODEL_NOT_FOUND','loaded_instances':[],'models':[]}
                else:
                    loaded=[x for x in (target.get('loaded_instances') or []) if isinstance(x,dict)]
                    if len(loaded)==1 and loaded[0].get('id'):
                        inst=loaded[0]
                        result={'ok':True,'model_key':target.get('key'), 'instance_id':inst.get('id'), 'loaded_instances':loaded, 'model_size_bytes':target.get('size_bytes'), 'quantization':target.get('quantization'), 'max_context_length':target.get('max_context_length')}
                    elif len(loaded)==0 or (len(loaded)==1 and not loaded[0].get('id')):
                        result={'ok':False,'error':'LOCAL_MODEL_NOT_LOADED','model_key':target.get('key'),'loaded_instances':[],'models':[target.get('key')]}
                    else:
                        result={'ok':False,'error':'MULTIPLE_LOCAL_MODEL_INSTANCES','model_key':target.get('key'),'loaded_instances':loaded}
        except Exception as e:
            result={'ok':False,'error':f'LOCAL_MODEL_MANAGEMENT_ERROR: {e}','loaded_instances':[]}
        self._local_instance_cache=result; self._local_instance_cache_ts=time.time()
        if not result.get('ok'):
            _PROVIDER_VERIFIED.pop((self.local_url,self.local_model),None)
        return result

    def _invalidate_local_instance_cache(self):
        self._local_instance_cache=None
        self._local_instance_cache_ts=0.0

    def master_provider(self):
        return 'router'

    def inference_verified(self, provider):
        if provider == 'local': return bool(_PROVIDER_VERIFIED.get((self.local_url, self.local_model)))
        return bool(_PROVIDER_VERIFIED.get((self.router_endpoint(), self.router_model)))

    async def health(self,force=False):
        now=time.time()
        if not force and self._health_cache is not None and now-self._health_cache_ts < self.health_cache_seconds:
            return self._health_cache
        async with self._health_lock:
            if self._health_cache is not None and (self._health_cache_ts>=now or (not force and time.time()-self._health_cache_ts < self.health_cache_seconds)):
                return self._health_cache
            router_url=self.router_endpoint()
            router_key=(router_url,self.router_model)
            local_key=(self.local_url,self.local_model)
            out={'local':{'enabled':self.local_enabled,'url':self.local_url,'model':self.local_model,'roles':self.roles,'agents':catalog(),'inference_verified':bool(_PROVIDER_VERIFIED.get(local_key))},'router':{'configured':bool(router_url),'url':router_url,'model':self.router_model,'azure':bool(self.azure_endpoint),'azure_style':self.azure_mode() if self.azure_endpoint else None,'api_version':self.azure_version if self.azure_endpoint else None,'router_model_version':self.azure_router_version if self.azure_endpoint else None,'endpoint_source':'AZURE_ENDPOINT' if self.azure_endpoint else ('MODEL_ROUTER_URL' if self.router_url else None),'auth_source':'AZURE_API_KEY' if self.azure_endpoint and self.azure_key else ('MODEL_ROUTER_API_KEY' if self.router_url and self.project_key else None),'key_configured':bool(self.azure_key if self.azure_endpoint else self.project_key),'inference_verified':bool(_PROVIDER_VERIFIED.get(router_key)),'last_error':self.last_error.get('master',''),'last_response':self.last_response.get('master',{}),'hint':''}}
            async def probe(url,headers=None,expected_model=None,enabled=True):
                started=time.monotonic()
                if not url or not enabled:return {'configured':bool(url),'reachable':False,'skipped':True,'model_present':False if expected_model else None,'latency_ms':0}
                try:
                    async with httpx.AsyncClient(timeout=4) as c:r=await c.get(url,headers=headers or {})
                    result={'configured':True,'reachable':True,'status':r.status_code,'latency_ms':round((time.monotonic()-started)*1000)}
                    try:
                        body=r.json()
                        result['models']=[x.get('id') for x in body.get('data',[]) if isinstance(x,dict) and x.get('id')]
                        if expected_model:result['model_present']=expected_model in result['models']
                    except Exception:pass
                    result['note']='Reachability only. GET may be unsupported; use Test inference to verify a completion.'
                    return result
                except Exception as e:return {'configured':True,'reachable':False,'error':type(e).__name__,'model_present':False if expected_model else None,'latency_ms':round((time.monotonic()-started)*1000)}
            local_probe_url=self.local_url.rsplit('/chat/completions',1)[0]+'/models' if '/chat/completions' in self.local_url else self.local_url
            router_probe_url=self.router_endpoint()
            async def local_probe():
                if not self.local_enabled:return {'ok':False,'error':'LOCAL_MODELS_DISABLED','loaded_instances':[]}
                return await self._local_loaded_instance(force=force)
            local_state,local_probe_result,router_probe=await asyncio.gather(
                local_probe(),
                probe(local_probe_url,self.provider_config('local')[2],self.local_model,enabled=self.local_enabled),
                probe(router_probe_url,self.provider_config('router')[2]),
            )
            out['local']['management_url']=self.local_management_url
            out['local']['loaded_instances']=local_state.get('loaded_instances',[])
            out['local']['loaded_instance_count']=len(local_state.get('loaded_instances',[]))
            out['local']['instance_id']=local_state.get('instance_id')
            out['local']['model_key']=local_state.get('model_key',self.local_model)
            out['local']['single_instance']=local_state.get('ok') is True
            out['local']['instance_error']=local_state.get('error')
            if local_state.get('loaded_instances'):
                out['local']['instance_config']=local_state['loaded_instances'][0].get('config',{}) if len(local_state['loaded_instances'])==1 else [x.get('config',{}) for x in local_state['loaded_instances']]
            if not out['router']['configured']:
                out['router']['hint']='Set AZURE_ENDPOINT + AZURE_API_KEY + AZURE_DEPLOYMENT, or MODEL_ROUTER_URL + MODEL_ROUTER_API_KEY + MODEL_ROUTER_MODEL.'
            out['local']['embedding']={'enabled':self.embedding_enabled,'model':self.embedding_model,'url':self.embedding_url or (self.local_url.rsplit('/chat/completions',1)[0]+'/embeddings'),'cooldown_active':time.time() < self._embedding_unavailable_until}
            out['local']['probe_url']=local_probe_url
            out['router']['probe_url']=router_probe_url
            out['local']['probe']=local_probe_result
            out['router']['probe']=router_probe
            for provider,item in out.items():
                url,model,_=self.provider_config(provider)
                item['configured']=bool(url)
                item.setdefault('enabled',True)
                item['checked_at']=datetime.now(timezone.utc).isoformat()
                stamp=_PROVIDER_SUCCESS.get((url,model))
                item['last_success_at']=stamp if isinstance(stamp,str) else None
                p=item['probe']
                item['reachable']=bool(p.get('reachable'))
                item['latency_ms']=p.get('latency_ms')
                item['endpoint_source']='LOCAL_MODEL_URL' if provider=='local' else item.get('endpoint_source')
                item['auth_source']='LOCAL_MODEL_API_KEY' if provider=='local' and self.local_key else item.get('auth_source')
                if not item['enabled']:state='disabled'
                elif not url:state='not_configured'
                elif not item['reachable']:state='offline'
                elif p.get('status') in {401,403} or (p.get('status') or 0)>=500:state='degraded'
                elif provider=='local' and not local_state.get('ok'):state='degraded'
                elif item['inference_verified']:state='ready'
                else:state='reachable'
                item['state']=state
                item['error']=p.get('error') or (f'HTTP {p["status"]}' if state=='degraded' and p.get('status') in {401,403} else None) or (local_state.get('error') if provider=='local' and item['enabled'] else None)
                if state in {'offline','degraded'}:
                    self._verification(provider,False)
                    item['inference_verified']=False
            self._health_cache=out
            self._health_cache_ts=time.time()
            return out

    async def test_local(self):
        url, configured_model, headers = self.provider_config('local')
        if not self.local_enabled:
            return {'ok': False, 'enabled': False, 'error': 'LOCAL_MODELS_DISABLED', 'endpoint': url, 'model': configured_model}
        # Verification shares the same per-provider lock as Worker inference and
        # resolves an already-loaded LM Studio instance before POSTing. This prevents
        # a health/test request racing a Worker request and causing a JIT-loaded second
        # instance when LM Studio JIT is enabled.
        lock=self._locks.setdefault('local',asyncio.Lock())
        async with lock:
            state=await self._local_loaded_instance(force=True)
            if not state.get('ok'):
                self._verification('local',False)
                return {'ok':False,'enabled':True,'endpoint':url,'model':configured_model,'error':state.get('error'),'loaded_instances':state.get('loaded_instances',[]),'management_url':self.local_management_url}
            instance_id=state['instance_id']
            # The verify call only needs to prove the loaded instance can produce a
            # visible completion - it is not a real work package, so it must not pay
            # for hidden reasoning tokens. Qwen3's chat template honors
            # chat_template_kwargs.enable_thinking on LM Studio/vLLM-compatible
            # servers; a server that does not recognize the field simply ignores it
            # (OpenAI-compatible servers tolerate unknown top-level keys), so this is
            # a strict improvement with no fallback branch required. This only
            # shrinks the cost of the lightweight verify probe - it never touches
            # verify_timeout, self.timeout, or any field the real mission worker
            # path (chat()) sends, so normal Work Package inference is unaffected.
            # chat_template_kwargs.enable_thinking is a vLLM/SGLang-style
            # OpenAI-schema extension - LM Studio's llama.cpp backend does not
            # recognize it and silently ignores unknown fields, so it alone
            # does not actually disable thinking there (observed in practice:
            # the verify call kept taking as long as a real reasoning pass).
            # Qwen3's own chat template recognizes a literal "/no_think" in
            # the user turn and disables thinking regardless of which server
            # is hosting the model, since that parsing lives in the model's
            # template, not the API layer - so it is sent either way, and
            # chat_template_kwargs is kept for servers that do honor it.
            payload={'model':instance_id,'messages':[{'role':'user','content':'Reply: OK /no_think'}],'temperature':0,'max_tokens':self.verify_max_tokens,'chat_template_kwargs':{'enable_thinking':False}}
            try:
                async with httpx.AsyncClient(timeout=self.verify_timeout) as c:r=await c.post(url,json=payload,headers=headers)
                body=r.json() if 'json' in r.headers.get('content-type','') else {'text':r.text[:2000]}
                choice=((body.get('choices') or [{}])[0] if isinstance(body,dict) else {}) or {}
                message=choice.get('message') or {} if isinstance(choice,dict) else {}
                text=''
                if isinstance(message,dict):
                    text=message.get('content') or ''
                if not text and isinstance(choice,dict):
                    text=choice.get('text') or ''
                text=_visible_text(text)
                usage=body.get('usage') if isinstance(body,dict) else None
                ok=r.is_success and bool(text)
                self._verification('local',ok)
                error='' if ok else ('LOCAL_INFERENCE_EMPTY_RESPONSE' if r.is_success else f'LOCAL_INFERENCE_HTTP_{r.status_code}')
                return {'ok':ok,'enabled':True,'status':r.status_code,'status_text':getattr(r,'reason_phrase',''),'endpoint':url,'model':configured_model,'served_model':body.get('model') if isinstance(body,dict) else None,'instance_id':instance_id,'loaded_instances':state.get('loaded_instances',[]),'response':self._probe_response(body,text),'response_text':text,'usage':_public_metadata(usage) if usage else None,'error':error,'expected':'non-empty assistant completion content'}
            except Exception as e:
                self._verification('local',False)
                detail=str(e).strip() or type(e).__name__
                return {'ok':False,'enabled':True,'endpoint':url,'model':configured_model,'instance_id':instance_id,'error':f'{type(e).__name__}: {detail}'[:1200]}

    async def test_router(self):
        url,model,headers=self.provider_config('router')
        if not url:return {'ok':False,'error':'MODEL_ROUTER_NOT_CONFIGURED'}
        lock=self._locks.setdefault('router',asyncio.Lock())
        async with lock:
            # Keep the Master verification compatible across Foundry Model Router
            # deployments. Temperature is intentionally omitted because the router may
            # select reasoning models, and reasoning models have different parameter rules.
            # max_tokens is intentionally omitted too: a reasoning-capable router
            # deployment can need its own hidden-reasoning budget before "OK" is
            # visible, and a cap here risks reintroducing the same empty-response
            # failure verify_max_tokens=512 exists to avoid on the Worker side. This
            # is a one-shot verification call, not a repeated loop, so the token
            # cost of leaving it uncapped is small; see test_local's
            # chat_template_kwargs fix below for where the repeated-call cost
            # actually was.
            payload={'model':model,'messages':[{'role':'user','content':'Reply: OK'}],'reasoning_effort':os.getenv('MASTER_VERIFY_REASONING_EFFORT','low')}
            try:
                async with httpx.AsyncClient(timeout=self.verify_timeout) as c:r=await c.post(url,json=payload,headers=headers)
                body=r.json() if 'json' in r.headers.get('content-type','') else {'text':r.text[:2000]}
                text=(body.get('choices',[{}])[0].get('message',{}).get('content','') if isinstance(body,dict) else '')
                text=_visible_text(text)
                ok=r.is_success and bool(text)
                self._verification('router',ok)
                return {'ok':ok,'status':r.status_code,'endpoint':url,'model':model,'endpoint_source':'AZURE_ENDPOINT' if self.azure_endpoint else 'MODEL_ROUTER_URL','response':self._probe_response(body,text),'response_text':text,'expected':'non-empty completion','error':'' if ok else ('ROUTER_INFERENCE_EMPTY_RESPONSE' if r.is_success else f'ROUTER_INFERENCE_HTTP_{r.status_code}')}
            except Exception as e:
                self._verification('router',False)
                detail=str(e).strip() or type(e).__name__
                return {'ok':False,'endpoint':url,'model':model,'error':f'{type(e).__name__}: {detail}'[:1200]}
