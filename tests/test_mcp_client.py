import asyncio
import os

# Some review/CI environments take several seconds just to schedule a new Python subprocess
# (observed: ~7.3s in one reviewer's sandbox). The MCPStdio timeout governs how long we wait
# for an MCP *response* once the process is already up, not how long the OS takes to start
# it — but a short timeout could previously fire before a slow-starting process had produced
# anything, which was indistinguishable from a real protocol hang. The exit-detection fix in
# app/mcp_client.py (racing the read against process.wait()) makes a genuine startup failure
# surface immediately regardless of this value; this env var only controls the "how long do
# we wait for a healthy process to respond" budget, for environments slower than the
# 2s/1s defaults below.
MCP_TEST_TIMEOUT = float(os.getenv('BOUNTYPILOT_TEST_MCP_TIMEOUT', '8'))


def test_mcp_refresh_completes_initialized_handshake_before_tools_list():
    from app.mcp_client import MCPRemote

    client=MCPRemote('Test MCP','http://127.0.0.1:9999')
    calls=[]

    async def request(method, params=None):
        calls.append(('request',method))
        if method=='initialize':
            client.transport='sse'
            return {'protocolVersion':'2025-03-26'}
        if method=='tools/list':
            return {'tools':[{'name':'demo'}]}
        raise AssertionError(method)

    async def notify(method):
        calls.append(('notify',method))

    client.request=request
    client.notify=notify
    result=asyncio.run(client.refresh())

    assert result['ok'] is True
    assert calls == [
        ('request','initialize'),
        ('notify','notifications/initialized'),
        ('request','tools/list'),
    ]
    assert [x['name'] for x in result['tools']] == ['demo']


def test_mcp_refresh_retries_older_protocol_version():
    import asyncio
    from app.mcp_client import MCPRemote
    client=MCPRemote('Burp MCP','http://127.0.0.1:9876')
    calls=[]
    async def request(method, params=None):
        calls.append((method,(params or {}).get('protocolVersion')))
        if method=='initialize':
            if (params or {}).get('protocolVersion')=='2025-03-26':
                raise RuntimeError('unsupported protocol version')
            client.transport='sse'
            return {'protocolVersion':'2024-11-05'}
        if method=='tools/list': return {'tools':[{'name':'send_http1_request'}]}
        raise AssertionError(method)
    async def notify(method): calls.append((method,None))
    client.request=request; client.notify=notify
    result=asyncio.run(client.refresh())
    assert result['ok'] is True
    assert ('initialize','2025-03-26') in calls
    assert ('initialize','2024-11-05') in calls
    assert result['protocol_version']=='2024-11-05'


def test_mcp_stdio_discovers_and_calls_tools(tmp_path):
    import asyncio, sys, textwrap
    from app.mcp_client import MCPStdio
    server = tmp_path / 'server.py'
    server.write_text(textwrap.dedent('''
        import json, sys
        for line in sys.stdin:
            msg=json.loads(line)
            method=msg.get('method')
            if method=='initialize':
                out={'jsonrpc':'2.0','id':msg['id'],'result':{'protocolVersion':'2024-11-05','serverInfo':{'name':'fake-hexstrike','version':'1'}}}
            elif method=='notifications/initialized':
                continue
            elif method=='tools/list':
                out={'jsonrpc':'2.0','id':msg['id'],'result':{'tools':[{'name':'httpx_probe','description':'probe','inputSchema':{'type':'object'}}]}}
            elif method=='tools/call':
                out={'jsonrpc':'2.0','id':msg['id'],'result':{'content':[{'type':'text','text':'HEXSTRIKE_OK'}]}}
            else:
                continue
            print(json.dumps(out), flush=True)
    '''))
    client=MCPStdio('Fake HexStrike', f'{sys.executable} {server}', timeout=MCP_TEST_TIMEOUT)
    async def run():
        found=await client.refresh()
        assert found['ok'] is True
        assert found['transport']=='stdio'
        assert found['tools'][0]['name']=='httpx_probe'
        called=await client.call('httpx_probe', {})
        assert called['content'][0]['text']=='HEXSTRIKE_OK'
        await client.close()
    asyncio.run(run())


def test_mcp_stdio_surfaces_startup_stderr_on_process_exit(tmp_path):
    import asyncio, sys, textwrap
    from app.mcp_client import MCPStdio
    server = tmp_path / 'broken_server.py'
    server.write_text(textwrap.dedent('''
        import sys
        print("FastMCP startup failed: unsupported --server argument", file=sys.stderr, flush=True)
        sys.exit(2)
    '''))
    client = MCPStdio('Broken HexStrike', f'{sys.executable} {server}', timeout=MCP_TEST_TIMEOUT)
    result = asyncio.run(client.refresh())
    assert result['ok'] is False
    assert 'process exited with code 2' in result['error']
    assert 'unsupported --server argument' in result['error']


def test_mcp_stdio_reports_malformed_command_without_hiding_value_error():
    import asyncio
    from app.mcp_client import MCPStdio
    client = MCPStdio('Broken HexStrike', "python 'unterminated", timeout=MCP_TEST_TIMEOUT)
    result = asyncio.run(client.refresh())
    assert result['ok'] is False
    assert 'command parsing failed' in result['error']
    assert 'No closing quotation' in result['error']


def test_mcp_stdio_surfaces_exit_promptly_even_with_a_slow_generous_timeout(tmp_path):
    """Proves the actual fix, not just a bigger number: a process that is slow to start
    (simulated here with a deliberate pre-exit sleep, standing in for a slow CI/sandbox
    subprocess scheduler) but then exits immediately must be reported promptly — bounded
    by its own real exit time, not by the (now generous) `timeout`. Before the exit-
    detection fix, this scenario could only ever be reported once the full timeout had
    elapsed, conflating 'slow to start' with 'hung' or requiring an impractically short
    timeout to catch quickly."""
    import asyncio, sys, textwrap, time
    from app.mcp_client import MCPStdio
    server = tmp_path / 'slow_then_broken_server.py'
    server.write_text(textwrap.dedent('''
        import sys, time
        time.sleep(0.3)  # stands in for a slow subprocess scheduler in a loaded environment
        print("FastMCP startup failed: unsupported --server argument", file=sys.stderr, flush=True)
        sys.exit(2)
    '''))
    client = MCPStdio('Slow Then Broken', f'{sys.executable} {server}', timeout=30)
    start = time.monotonic()
    result = asyncio.run(client.refresh())
    elapsed = time.monotonic() - start
    assert result['ok'] is False
    assert 'process exited with code 2' in result['error']
    assert 'unsupported --server argument' in result['error']
    # The real assertion: even with a 30s timeout budget, failure was reported in well under
    # it — bounded by the process's own ~0.3s lifetime plus scheduling overhead, not by
    # waiting out the configured timeout.
    assert elapsed < 10, f"exit was not detected promptly (took {elapsed:.1f}s with a 30s timeout)"


def test_mcp_stdio_discovery_succeeds_even_with_slow_subprocess_startup(tmp_path):
    """Successful discovery must still work when the subprocess is slow to become ready
    (simulated with a startup sleep before the server begins reading stdin), proving the
    configurable/generous timeout genuinely accommodates slow environments rather than
    only being tested against fast-failing ones."""
    import asyncio, sys, textwrap
    from app.mcp_client import MCPStdio
    server = tmp_path / 'slow_start_server.py'
    server.write_text(textwrap.dedent('''
        import json, sys, time
        time.sleep(0.3)  # stands in for a slow subprocess scheduler in a loaded environment
        for line in sys.stdin:
            msg=json.loads(line)
            method=msg.get('method')
            if method=='initialize':
                out={'jsonrpc':'2.0','id':msg['id'],'result':{'protocolVersion':'2024-11-05','serverInfo':{'name':'slow-fake','version':'1'}}}
            elif method=='notifications/initialized':
                continue
            elif method=='tools/list':
                out={'jsonrpc':'2.0','id':msg['id'],'result':{'tools':[{'name':'slow_tool','description':'d','inputSchema':{'type':'object'}}]}}
            else:
                continue
            print(json.dumps(out), flush=True)
    '''))
    client = MCPStdio('Slow Start', f'{sys.executable} {server}', timeout=MCP_TEST_TIMEOUT)
    async def run():
        found = await client.refresh()
        assert found['ok'] is True
        assert found['tools'][0]['name'] == 'slow_tool'
        await client.close()
    asyncio.run(run())
