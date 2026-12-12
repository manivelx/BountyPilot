import asyncio
import json
import os
import shlex
import uuid
from urllib.parse import urljoin, urlsplit

import httpx


class MCPError(RuntimeError):
    pass




class MCPStdio:
    """MCP stdio transport for a local subprocess such as FastMCP."""

    def __init__(self, name, command, timeout=5, call_timeout=300, cwd=None):
        self.name = name
        self.command = command
        self.timeout = timeout
        self.call_timeout = call_timeout
        self.cwd = cwd
        self.protocol_version = '2025-03-26'
        self.tools = []
        self.server_info = {}
        self.transport = 'stdio'
        self._process = None
        self._stderr_task = None
        self._stderr_tail = []
        self._lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._initialized = False

    async def _ensure_process(self):
        if self._process is not None and self._process.returncode is None:
            return
        try:
            argv = shlex.split(self.command)
        except ValueError as exc:
            raise MCPError(f'{self.name} stdio command parsing failed: {exc}') from None
        if not argv:
            raise MCPError(f'{self.name} stdio command is empty')
        self._stderr_tail = []
        # asyncio.StreamReader.readline() defaults to a 64KiB line limit and
        # raises ValueError("Separator is not found, and chunk exceed the
        # limit") rather than returning a partial line when a single JSON-RPC
        # response exceeds it. A tools/list response enumerating a large tool
        # catalog (HexStrike's ~150+ tools, each with a full JSON schema) is a
        # single line that can comfortably exceed 64KiB, which made a fully
        # healthy MCP handshake fail with what looked like a protocol bug.
        # stdin/stdout/stderr all share this limit per asyncio's subprocess
        # implementation, so it must be raised for the whole process.
        stream_limit = int(os.getenv('MCP_STDIO_STREAM_LIMIT', str(16 * 1024 * 1024)))
        self._process = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True, cwd=self.cwd,
            env={**os.environ, 'PYTHONUNBUFFERED':'1'}, limit=stream_limit
        )
        async def drain_stderr():
            try:
                while self._process and self._process.stderr:
                    line = await self._process.stderr.readline()
                    if not line:
                        break
                    # Keep a bounded diagnostic tail instead of silently discarding
                    # startup errors emitted by FastMCP or its REST client.
                    self._stderr_tail.append(line.decode(errors='replace').strip()[:400])
                    del self._stderr_tail[:-12]
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        self._stderr_task = asyncio.create_task(drain_stderr())

    def _stderr_diagnostic(self):
        return ' | '.join(line for line in self._stderr_tail if line)[-1600:]

    async def _send(self, message):
        await self._ensure_process()
        if not self._process or self._process.returncode is not None:
            raise MCPError(f'{self.name} stdio process is not running')
        self._process.stdin.write((json.dumps(message, separators=(',', ':')) + '\n').encode())
        await self._process.stdin.drain()

    async def _raise_process_exited(self, process):
        if self._stderr_task and not self._stderr_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._stderr_task), 0.25)
            except asyncio.TimeoutError:
                pass
        detail = self._stderr_diagnostic()
        raise MCPError(f'{self.name} stdio process exited with code {process.returncode}' + (f'; stderr: {detail}' if detail else ''))

    async def _read_response(self, request_id):
        if not self._process or not self._process.stdout:
            raise MCPError(f'{self.name} stdio process has no stdout')
        while True:
            process = self._process
            read_task = asyncio.ensure_future(process.stdout.readline())
            # A real process exit is detected by racing the read against process.wait(),
            # not by waiting for the read to time out and only then checking returncode.
            # That previous ordering meant a process that failed to start or exited
            # immediately was only ever reported once the full `timeout` had elapsed, and a
            # subprocess that simply takes longer than `timeout` to be scheduled by the OS
            # (slow CI/sandbox startup) was indistinguishable from a real protocol hang.
            exit_task = None if process.returncode is not None else asyncio.ensure_future(process.wait())
            pending = {read_task} | ({exit_task} if exit_task else set())
            done, still_pending = await asyncio.wait(pending, timeout=self.timeout, return_when=asyncio.FIRST_COMPLETED)
            async def _cancel_quietly(task):
                if task is None or task.done():
                    return
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            if exit_task is not None and exit_task in done and read_task not in done:
                # Process exited (or had already exited) before producing a line — surface
                # this immediately, bounded by however fast the OS actually reports it, not
                # by `timeout`. read_task is cancelled since stdout is going away anyway.
                await _cancel_quietly(read_task)
                await self._raise_process_exited(process)
            if not done:
                # Neither the process exited nor did it answer within `timeout` — a genuine
                # protocol-level hang (or a real need for a longer timeout), not conflated
                # with startup latency or a process crash.
                await _cancel_quietly(read_task)
                await _cancel_quietly(exit_task)
                raise MCPError(f'{self.name} timed out waiting for an MCP response after {self.timeout}s') from None
            await _cancel_quietly(exit_task)
            line = read_task.result()
            if not line:
                await self._process.wait()
                if self._stderr_task and not self._stderr_task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(self._stderr_task), 0.25)
                    except asyncio.TimeoutError:
                        pass
                code = self._process.returncode
                detail = self._stderr_diagnostic()
                raise MCPError(f'{self.name} stdio process exited with code {code}' + (f'; stderr: {detail}' if detail else ''))
            try:
                message = json.loads(line.decode(errors='replace'))
            except json.JSONDecodeError:
                continue
            if not isinstance(message, dict):
                continue
            if str(message.get('id', '')) != str(request_id):
                continue
            if message.get('error') is not None:
                error = message['error']
                code = error.get('code', 'unknown') if isinstance(error, dict) else 'unknown'
                detail = error.get('message') if isinstance(error, dict) else None
                raise MCPError(f'{self.name} JSON-RPC error {code}{": " + str(detail) if detail else ""}')
            if 'result' not in message:
                raise MCPError(f'{self.name} returned an unreadable MCP response')
            return message['result']

    async def request(self, method, params=None):
        async with self._lock:
            request_id = uuid.uuid4().hex
            await self._send({'jsonrpc':'2.0','id':request_id,'method':method,'params':params or {}})
            return await self._read_response(request_id)

    async def notify(self, method, params=None):
        async with self._lock:
            await self._send({'jsonrpc':'2.0','method':method,'params':params or {}})

    async def _refresh(self):
        if not self._initialized:
            last_error = None
            for version in ['2025-03-26', '2024-11-05', '2024-10-07']:
                try:
                    if last_error is not None:
                        await self.close()
                    self.protocol_version = version
                    result = await self.request('initialize', {'protocolVersion':version,'capabilities':{},'clientInfo':{'name':'BountyPilot','version':os.getenv('BOUNTYPILOT_VERSION','12.0.0')}})
                    if not isinstance(result, dict) or not result.get('protocolVersion'):
                        raise MCPError('Initialize response is missing protocolVersion')
                    self.protocol_version = str(result['protocolVersion'])
                    self.server_info = result.get('serverInfo') or {}
                    await self.notify('notifications/initialized')
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    # Only negotiate another protocol version when the peer actually
                    # rejects the requested version. Startup/command/process errors
                    # must fail fast instead of burning all retries and hiding stderr.
                    message = str(exc).lower()
                    protocol_mismatch = 'unsupported protocol version' in message or 'protocol version not supported' in message
                    if not protocol_mismatch:
                        break
            if last_error is not None:
                raise last_error
        discovered, cursor, seen = [], None, set()
        for _ in range(100):
            result = await self.request('tools/list', {} if cursor is None else {'cursor':cursor})
            if not isinstance(result, dict) or not isinstance(result.get('tools'), list):
                raise MCPError('tools/list response is missing a tools array')
            discovered.extend(x for x in result['tools'] if isinstance(x,dict) and x.get('name'))
            cursor=result.get('nextCursor')
            if not cursor:
                self.tools=list({x['name']:x for x in discovered}.values())
                self._initialized=True
                return {'ok':True,'transport':'stdio','protocol_version':self.protocol_version,'server_info':self.server_info,'tools':self.tools}
            if cursor in seen:
                raise MCPError('tools/list repeated its pagination cursor')
            seen.add(cursor)
        raise MCPError('tools/list pagination limit exceeded')

    async def refresh(self):
        async with self._refresh_lock:
            try:
                return await asyncio.wait_for(self._refresh(), timeout=self.timeout * 2)
            except Exception as exc:
                detail=str(exc).strip()
                if not detail:
                    detail=type(exc).__name__
                stderr=self._stderr_diagnostic()
                error=f'{type(exc).__name__}: {detail}' if not isinstance(exc,MCPError) else detail
                if stderr and stderr not in error:
                    error += '; stderr: ' + stderr
                await self.close()
                return {'ok':False,'error':error[:2200],'transport':'stdio','tools':[]}

    async def call(self, tool_name, args):
        async with self._refresh_lock:
            if not self._initialized:
                result=await self._refresh()
                if not result.get('ok'):
                    raise MCPError(result.get('error','MCP discovery failed'))
            try:
                return await asyncio.wait_for(self.request('tools/call', {'name':tool_name,'arguments':args or {}}), self.call_timeout)
            except BaseException:
                await self.close()
                raise

    async def close(self):
        self._initialized=False
        self.tools=[]
        if self._stderr_task:
            self._stderr_task.cancel()
            try:
                await self._stderr_task
            except asyncio.CancelledError:
                pass
            self._stderr_task=None
        process=self._process
        self._process=None
        if process:
            try:
                if process.returncode is None:
                    process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), 1.5)
                    except asyncio.TimeoutError:
                        process.kill()
                        await process.wait()
            except ProcessLookupError:
                pass


class MCPRemote:
    """MCP HTTP/SSE transport. Discovery is read-only; calls are never replayed."""

    def __init__(self, name, url, api_key='', timeout=6):
        self.name = name
        self.url = url.rstrip('/')
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.session_id = None
        self.protocol_version = '2025-03-26'
        self.tools = []
        self.server_info = {}
        self.transport = None
        self._lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._initialized = False
        self._sse_client = self._sse_response = self._sse_task = None
        self._sse_context = self._sse_endpoint = None
        self._sse_pending = {}

    def _headers(self):
        headers = {'accept': 'application/json, text/event-stream', 'content-type': 'application/json'}
        if self.api_key:
            headers['authorization'] = 'Bearer ' + self.api_key
        if self.session_id:
            headers['mcp-session-id'] = self.session_id
        if self.protocol_version and self.transport == 'streamable':
            headers['MCP-Protocol-Version'] = self.protocol_version
        return headers

    @staticmethod
    def _parse_sse_payload(data):
        raw = '\n'.join(data).strip()
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return raw

    @staticmethod
    async def _events(response):
        event, data = '', []
        async for line in response.aiter_lines():
            if line.startswith('event:'):
                event = line[6:].strip()
            elif line.startswith('data:'):
                data.append(line[5:].lstrip())
            elif not line.strip():
                if data:
                    yield event, MCPRemote._parse_sse_payload(data)
                event, data = '', []
        if data:
            yield event, MCPRemote._parse_sse_payload(data)

    def _result(self, message, request_id):
        if not isinstance(message, dict) or str(message.get('id', '')) != request_id:
            raise MCPError(f'{self.name} returned a mismatched MCP response')
        if message.get('error') is not None:
            error = message['error']
            code = error.get('code', 'unknown') if isinstance(error, dict) else 'unknown'
            raise MCPError(f'{self.name} JSON-RPC error {code}')
        if 'result' not in message:
            raise MCPError(f'{self.name} returned an unreadable MCP response')
        return message['result']

    async def _post_streamable(self, method, params=None):
        request_id = uuid.uuid4().hex
        payload = {'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params or {}}
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            async with client.stream('POST', self.url, headers=self._headers(), json=payload) as response:
                if response.status_code >= 400:
                    raise MCPError(f'{self.name} HTTP {response.status_code}')
                self.session_id = response.headers.get('mcp-session-id') or self.session_id
                if 'text/event-stream' in response.headers.get('content-type', '').lower():
                    async for _, message in self._events(response):
                        if isinstance(message, dict) and str(message.get('id', '')) == request_id:
                            return self._result(message, request_id)
                    raise MCPError(f'{self.name} SSE response closed before the RPC reply')
                await response.aread()
                try:
                    message = response.json()
                except ValueError:
                    raise MCPError(f'{self.name} returned an unreadable MCP response') from None
                return self._result(message, request_id)

    async def _open_sse(self):
        if self._sse_task and not self._sse_task.done() and self._sse_endpoint:
            return
        await self._close_sse()
        urls = [self.url]
        if not urlsplit(self.url).path.strip('/'):
            urls.append(self.url + '/sse')
        for url in urls:
            client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=min(self.timeout, 4)), follow_redirects=False)
            context = client.stream('GET', url, headers={**self._headers(), 'accept': 'text/event-stream', 'cache-control': 'no-cache'})
            try:
                response = await asyncio.wait_for(context.__aenter__(), self.timeout)
            except BaseException:
                await client.aclose()
                raise
            if response.status_code >= 400 or 'text/event-stream' not in response.headers.get('content-type', '').lower():
                await context.__aexit__(None, None, None)
                await client.aclose()
                if url != urls[-1]:
                    continue
                raise MCPError(f'{self.name} SSE HTTP {response.status_code}; expected text/event-stream')
            self._sse_client, self._sse_response, self._sse_context = client, response, context
            break
        first = asyncio.Event()
        errors = []

        async def reader():
            try:
                async for event, payload in self._events(response):
                    if event == 'endpoint' and isinstance(payload, str):
                        endpoint = urljoin(url, payload)
                        original, announced = urlsplit(url), urlsplit(endpoint)
                        if (original.scheme, original.netloc) != (announced.scheme, announced.netloc):
                            raise MCPError('SSE message endpoint must have the configured origin')
                        self._sse_endpoint = endpoint
                        first.set()
                    elif isinstance(payload, dict):
                        queue = self._sse_pending.get(str(payload.get('id', '')))
                        if queue is not None and queue.empty():
                            queue.put_nowait(payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                errors.append(str(exc) if isinstance(exc, MCPError) else type(exc).__name__)
            finally:
                self._initialized = False
                self.tools = []
                for queue in self._sse_pending.values():
                    if queue.empty():
                        queue.put_nowait(MCPError(f'{self.name} SSE connection closed'))
                first.set()

        self._sse_task = asyncio.create_task(reader())
        try:
            await asyncio.wait_for(first.wait(), timeout=self.timeout)
            if not self._sse_endpoint or self._sse_task.done():
                raise MCPError(errors[0] if errors else f'{self.name} SSE closed before endpoint announcement')
        except BaseException:
            await self._close_sse()
            raise

    async def _post_legacy_sse(self, method, params=None):
        await self._open_sse()
        request_id = uuid.uuid4().hex
        payload = {'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params or {}}
        queue = asyncio.Queue(maxsize=1)
        self._sse_pending[request_id] = queue
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                response = await client.post(self._sse_endpoint, headers=self._headers(), json=payload)
            if response.status_code >= 400:
                raise MCPError(f'{self.name} MCP message HTTP {response.status_code}')
            try:
                message = response.json()
            except ValueError:
                message = None
            if not isinstance(message, dict) or 'id' not in message:
                message = await asyncio.wait_for(queue.get(), timeout=self.timeout)
            if isinstance(message, Exception):
                raise message
            return self._result(message, request_id)
        finally:
            self._sse_pending.pop(request_id, None)

    async def _close_sse(self):
        if self._sse_task:
            self._sse_task.cancel()
            try:
                await self._sse_task
            except asyncio.CancelledError:
                pass
        self._sse_task = self._sse_endpoint = None
        self._sse_pending.clear()
        if self._sse_context:
            await self._sse_context.__aexit__(None, None, None)
        if self._sse_client:
            await self._sse_client.aclose()
        self._sse_context = self._sse_response = self._sse_client = None

    async def close(self):
        await self._close_sse()
        self._initialized = False
        self.tools = []
        self.transport = self.session_id = None

    async def request(self, method, params=None):
        async with self._lock:
            if self.transport == 'streamable':
                return await self._post_streamable(method, params)
            if self.transport == 'sse':
                return await self._post_legacy_sse(method, params)
            try:
                result = await self._post_streamable(method, params)
                self.transport = 'streamable'
                return result
            except Exception as first:
                try:
                    self.session_id = None
                    result = await self._post_legacy_sse(method, params)
                    self.transport = 'sse'
                    return result
                except Exception as second:
                    raise MCPError(f'{self.name} negotiation failed: HTTP={type(first).__name__}; SSE={second if isinstance(second, MCPError) else type(second).__name__}') from None

    async def notify(self, method):
        async with self._lock:
            if self.transport not in {'streamable', 'sse'}:
                raise MCPError(f'{self.name} MCP transport not initialized')
            if self.transport == 'sse':
                await self._open_sse()
            endpoint = self._sse_endpoint if self.transport == 'sse' else self.url
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                response = await client.post(endpoint, headers=self._headers(), json={'jsonrpc': '2.0', 'method': method})
            if response.status_code >= 400:
                raise MCPError(f'{self.name} notification HTTP {response.status_code}')

    async def _refresh(self):
        if not self._initialized:
            last_error = None
            for version in ['2025-03-26', '2024-11-05', '2024-10-07']:
                self.protocol_version = version
                try:
                    if last_error is not None:
                        await self.close()
                    result = await self.request('initialize', {'protocolVersion': version, 'capabilities': {}, 'clientInfo': {'name': 'BountyPilot', 'version':os.getenv('BOUNTYPILOT_VERSION','11.1.0')}})
                    if not isinstance(result, dict) or not result.get('protocolVersion'):
                        raise MCPError('Initialize response is missing protocolVersion')
                    self.protocol_version = str(result['protocolVersion'])
                    self.server_info = result.get('serverInfo') or {}
                    await self.notify('notifications/initialized')
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
            if last_error is not None:
                raise last_error
        discovered, cursor, seen = [], None, set()
        for _ in range(100):
            result = await self.request('tools/list', {} if cursor is None else {'cursor': cursor})
            if not isinstance(result, dict) or not isinstance(result.get('tools'), list):
                raise MCPError('tools/list response is missing a tools array')
            discovered.extend(item for item in result['tools'] if isinstance(item, dict) and item.get('name'))
            cursor = result.get('nextCursor')
            if not cursor:
                self.tools = list({item['name']: item for item in discovered}.values())
                self._initialized = True
                return {'ok': True, 'transport': self.transport, 'protocol_version': self.protocol_version, 'server_info': self.server_info, 'tools': self.tools}
            if cursor in seen:
                raise MCPError('tools/list repeated its pagination cursor')
            seen.add(cursor)
        raise MCPError('tools/list pagination limit exceeded')

    async def refresh(self):
        async with self._refresh_lock:
            try:
                return await asyncio.wait_for(self._refresh(), timeout=self.timeout * 2)
            except Exception as exc:
                transport = self.transport
                await self.close()
                error = str(exc) if isinstance(exc, MCPError) else type(exc).__name__
                return {'ok': False, 'error': error, 'transport': transport, 'tools': []}

    async def call(self, tool_name, args):
        async with self._refresh_lock:
            if not self._initialized:
                await asyncio.wait_for(self._refresh(), timeout=self.timeout * 2)
            try:
                return await self.request('tools/call', {'name': tool_name, 'arguments': args or {}})
            except BaseException:
                await self.close()
                raise
