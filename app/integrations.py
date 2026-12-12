import os
import json
from datetime import datetime, timezone
from urllib.parse import urlparse
import httpx
import time
import asyncio
from .mcp_client import MCPRemote, MCPStdio

class IntegrationRegistry:
    def __init__(self):
        self.items = {
            'burp_mcp': os.getenv('BURP_MCP_URL', 'http://127.0.0.1:9876').rstrip('/'),
            'hexstrike_mcp': os.getenv('HEXSTRIKE_MCP_URL', 'http://127.0.0.1:8888').rstrip('/'),
        }
        self.burp_key=os.getenv('BURP_MCP_API_KEY',os.getenv('DAST_API_KEY','')).strip()
        self.hexstrike_key = os.getenv('HEXSTRIKE_API_KEY', '').strip()
        self.hexstrike_mcp_command = os.getenv('HEXSTRIKE_MCP_COMMAND', '').strip()
        if not self.hexstrike_mcp_command:
            self.hexstrike_mcp_command = '/home/kali/hexstrike-ai/venv/bin/python /home/kali/hexstrike-ai/hexstrike_mcp.py --server http://127.0.0.1:8888'
        # The working directory the stdio bridge is launched from was previously
        # hardcoded to the default Kali install path, independent of
        # HEXSTRIKE_MCP_COMMAND. A deployment with HexStrike installed anywhere
        # else (a different user, a different distro, a container) would get an
        # opaque FileNotFoundError on every attempt even with a fully correct
        # HEXSTRIKE_MCP_COMMAND. HEXSTRIKE_MCP_CWD now lets that be set
        # explicitly, and otherwise it is derived from the script path inside
        # HEXSTRIKE_MCP_COMMAND itself so a custom command "just works".
        hexstrike_cwd = os.getenv('HEXSTRIKE_MCP_CWD', '').strip()
        if not hexstrike_cwd:
            script_parts = [p for p in self.hexstrike_mcp_command.split() if p.endswith('.py')]
            hexstrike_cwd = os.path.dirname(os.path.abspath(script_parts[0])) if script_parts else '/home/kali/hexstrike-ai'
        self._cache=None; self._cache_ts=0.0
        self._tools_cache={}
        self._hexstrike_rest_ready=False
        self.cache_seconds=max(0, float(os.getenv('HEALTH_CACHE_SECONDS','15')))
        self._health_lock=asyncio.Lock()
        self._last_success={}
        self._clients={
            'burp_mcp':MCPRemote('Burp MCP',self.items['burp_mcp'],self.burp_key),
            # 5s was for a per-message read; it was also being used for the
            # initialize + full tools/list handshake, which has to serialize a
            # schema for every one of HexStrike's registered tools (~150+) over
            # a subprocess pipe, sometimes across a VM NAT hop. A real,
            # healthy instance could lose a race against that timeout and be
            # misreported as a protocol error. HEXSTRIKE_MCP_HANDSHAKE_TIMEOUT
            # is the per-message read timeout actually used by MCPStdio;
            # HEXSTRIKE_TOOL_TIMEOUT remains the separate, much longer budget
            # for executing an actual tool (e.g. a long nmap/nuclei run).
            'hexstrike_mcp':MCPStdio('HexStrike MCP',self.hexstrike_mcp_command,timeout=float(os.getenv('HEXSTRIKE_MCP_HANDSHAKE_TIMEOUT','20')),call_timeout=float(os.getenv('HEXSTRIKE_TOOL_TIMEOUT','300')),cwd=hexstrike_cwd),
        }

    async def _tcp(self, url):
        try:
            p=urlparse(url)
            _, writer=await asyncio.wait_for(asyncio.open_connection(p.hostname,p.port or (443 if p.scheme=='https' else 80)),timeout=1)
            writer.close()
            await writer.wait_closed()
            return True
        except Exception:return False

    async def _http(self,url,headers=None,timeout=3,method='GET',payload=None):
        try:
            async with httpx.AsyncClient(timeout=timeout,follow_redirects=False) as c:
                r=await c.request(method,url,headers=headers or {},json=payload)
            return {'ok':r.is_success,'reachable':True,'status':r.status_code,'headers':dict(r.headers),'text':r.text}
        except Exception as e:
            # A bare exception class name ("ReadTimeout", "ConnectError") tells the
            # operator nothing actionable - which host:port it was, or what the
            # configured timeout even was. Spell it out so a slow-but-real
            # HexStrike/LM Studio instance is distinguishable from one that is
            # actually unreachable.
            kind=type(e).__name__
            if isinstance(e,(httpx.ConnectTimeout,httpx.ReadTimeout,httpx.WriteTimeout,httpx.PoolTimeout)):
                detail=f'{kind}: {method} {url} did not respond within {timeout}s'
            elif isinstance(e,httpx.ConnectError):
                detail=f'{kind}: could not connect to {url} ({e})'[:300]
            else:
                detail=f'{kind}: {e}'[:300] if str(e) else kind
            return {'ok':False,'reachable':False,'error':detail}

    async def _probe_burp(self,url):
        try:
            result=await self._clients['burp_mcp'].refresh()
            if result.get('ok'):
                self._tools_cache['burp_mcp']=result.get('tools',[])
                usable=bool(result.get('tools'))
                return {'url':url,'reachable':True,'usable':usable,'healthy':usable,'state':'ready' if usable else 'degraded','status':200,'transport':result.get('transport','MCP'),'capability':'MCP initialization and tool discovery verified; tool execution is checked per invocation','tool_count':len(result.get('tools',[])),'tools':[x.get('name') for x in result.get('tools',[])], 'protocol_version':result.get('protocol_version'),'server_version':result.get('server_info',{}).get('version'),'error':None if usable else 'MCP initialized but exposed no tools'}
            raise RuntimeError(result.get('error','MCP discovery failed'))
        except Exception as e:
            self._tools_cache['burp_mcp']=[]
            tcp=await self._tcp(url)
            return {'url':url,'reachable':tcp,'usable':False,'healthy':False,'state':'protocol_error' if tcp else 'offline','status':'TCP_LISTENER' if tcp else None,'transport':'MCP','capability':'MCP initialization/tool discovery not verified','tool_count':0,'tools':[],'error':str(e)}

    async def _probe_hexstrike(self,url):
        # REST health is the cheap gate. Only start/refresh the local MCP bridge
        # after HexStrike itself is confirmed healthy; this prevents an offline
        # MCP subprocess from making every UI health refresh wait for its timeout.
        headers={'X-API-Key':self.hexstrike_key} if self.hexstrike_key else {}
        # A HexStrike instance with a large registered tool catalog can take
        # longer than a couple seconds to answer /health, especially over a
        # VM NAT hop; 2s was tight enough to misreport a genuinely-starting
        # instance as offline. Configurable because tool catalog size varies.
        health_timeout=float(os.getenv('HEXSTRIKE_HEALTH_TIMEOUT','6'))
        health=await self._http(url+'/health',headers,timeout=health_timeout)
        health_payload={}
        if health.get('status')==200:
            try: health_payload=json.loads(health.get('text','{}'))
            except Exception: health_payload={}
        health_capable=(health.get('status')==200 and health_payload.get('status')=='healthy' and (health_payload.get('total_tools_available',0)>0 or isinstance(health_payload.get('tools_status'),dict)))
        reachable=bool(health.get('reachable')) or await self._tcp(url)
        if health_capable:
            result=await self._clients['hexstrike_mcp'].refresh()
            if result.get('ok') and result.get('tools'):
                self._tools_cache['hexstrike_mcp']=result['tools']
                self._hexstrike_rest_ready=True
                return {'url':url,'reachable':True,'usable':True,'healthy':True,'state':'ready','status':200,'transport':'stdio','capability':'HexStrike REST healthy; local FastMCP initialized and tool discovery verified','tool_count':len(result['tools']),'tools':[x.get('name') for x in result['tools']], 'protocol_version':result.get('protocol_version'),'server_version':result.get('server_info',{}).get('version'),'hexstrike_version':health_payload.get('version'),'health_endpoint':url+'/health','tools_endpoint':url+'/api/tools/status','error':None}
            self._tools_cache['hexstrike_mcp']=[]
            self._hexstrike_rest_ready=False
            return {'url':url,'reachable':True,'usable':False,'healthy':False,'state':'degraded','status':200,'transport':'stdio','capability':'REST health verified; MCP stdio initialization/tool discovery failed','tool_count':0,'tools':[],'hexstrike_version':health_payload.get('version'),'health_endpoint':url+'/health','tools_endpoint':url+'/api/tools/status','error':result.get('error') or 'MCP discovery failed'}
        self._tools_cache['hexstrike_mcp']=[]
        self._hexstrike_rest_ready=False
        return {'url':url,'reachable':reachable,'usable':False,'healthy':False,'state':'protocol_error' if reachable else 'offline','status':health.get('status'),'transport':'stdio','capability':'No verified HexStrike capability','tool_count':0,'tools':[],'hexstrike_version':health_payload.get('version'),'health_endpoint':url+'/health','tools_endpoint':url+'/api/tools/status','error':health.get('error') or 'HexStrike REST health unavailable'}

    async def health(self,force=False):
        now=time.monotonic()
        if not force and self._cache is not None and now-self._cache_ts<self.cache_seconds:return self._cache
        async with self._health_lock:
            if self._cache is not None and (self._cache_ts>=now or (not force and time.monotonic()-self._cache_ts<self.cache_seconds)):
                return self._cache
            async def checked(key,probe):
                start=time.monotonic()
                result=await probe(self.items[key])
                checked_at=datetime.now(timezone.utc).isoformat()
                if result.get('usable'):self._last_success[key]=checked_at
                result.update(checked_at=checked_at,last_success_at=self._last_success.get(key),latency_ms=round((time.monotonic()-start)*1000),endpoint_source='BURP_MCP_URL' if key=='burp_mcp' else 'HEXSTRIKE_MCP_URL')
                return result
            burp,hexstrike=await asyncio.gather(checked('burp_mcp',self._probe_burp),checked('hexstrike_mcp',self._probe_hexstrike))
            self._cache={'burp_mcp':burp,'hexstrike_mcp':hexstrike};self._cache_ts=time.monotonic();return self._cache

    async def refresh_tools(self,force=False):
        await self.health(force=force)
        return self._tools_cache

    async def close(self):
        await asyncio.gather(*(client.close() for client in self._clients.values()))

    def tool_catalog(self):
        out=[]
        for source,items in self._tools_cache.items():
            prefix='burp' if source=='burp_mcp' else 'hexstrike'
            for item in items:
                name=str(item.get('name','')).strip()
                if not name:continue
                desc=str(item.get('description','') or '')
                out.append({'tool':f'{prefix}.{name}','kind':'mcp','description':desc,'source':source,'remote_tool':name,'available':True,'status':'READY','input_schema':item.get('inputSchema') or item.get('input_schema') or {}})
        return out

    async def call_tool(self,tool,args):
        if '.' not in tool: raise RuntimeError('INVALID_EXTERNAL_TOOL')
        prefix,name=tool.split('.',1)
        source='burp_mcp' if prefix=='burp' else 'hexstrike_mcp' if prefix=='hexstrike' else None
        if not source: raise RuntimeError('UNKNOWN_EXTERNAL_TOOL')
        client=self._clients[source]
        result=await client.call(name,args)
        ok=not (isinstance(result,dict) and (result.get('isError') is True or result.get('ok') is False))
        return {'ok':ok,'integration':prefix,'tool':name,'result':result,**({'error':'MCP_TOOL_FAILED'} if not ok else {})}
