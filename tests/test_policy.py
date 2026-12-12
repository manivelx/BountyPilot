from app.scope import Scope
from app.policy import Policy


def test_policy_blocks_out_of_scope_targets_without_tool_allowlist():
    p=Policy(Scope('target.example.com:443','',''))
    assert p.check('network.http_get',{'url':'https://target.example.com/a'})[0]
    assert not p.check('network.http_get',{'url':'https://other.example.com/a'})[0]
    # The authorization gate does not maintain a per-tool allowlist.
    assert p.check('future.security.tool',{'host':'target.example.com'})[0]
    assert not p.check('future.security.tool',{'host':'other.example.com'})[0]


def test_terminal_scope_checks_explicit_network_target():
    p=Policy(Scope('target.example.com:443','',''))
    assert p.check('terminal.exec',{'command':'curl https://target.example.com/test'})[0]
    assert not p.check('terminal.exec',{'command':'curl https://other.example.com/test'})[0]


def test_terminal_scope_allows_local_kali_commands():
    p=Policy(Scope('target.example.com:443','',''))
    assert p.check('terminal.exec',{'command':'printf ok'})[0]


def test_terminal_keeps_in_scope_network_access():
    p=Policy(Scope('127.0.0.1'))
    ok,_=p.check('terminal.exec',{'command':'curl http://127.0.0.1:8080/'})
    assert ok is True
    ok,_=p.check('terminal.exec',{'command':'curl https://example.com/'})
    assert ok is False


def test_terminal_scope_checks_targets_without_a_tool_allowlist():
    p=Policy(Scope('authorized.com'))
    cases=[
        "python3 -c \"import requests; requests.get('https://evil.com')\"",
        "openssl s_client -connect evil.com:443",
        "telnet evil.com 9001",
        "curl https://authorized.com && telnet evil.com 9001",
    ]
    for command in cases:
        ok,_=p.check('terminal.exec',{'command':command})
        assert ok is False, command
    assert p.check('terminal.exec',{'command':"python3 -c \"import requests; requests.get('https://authorized.com')\""})[0]
    assert p.check('terminal.exec',{'command':'openssl s_client -connect authorized.com:443'})[0]
    assert p.check('terminal.exec',{'command':'python3 -c "print(1)"'})[0]


def test_terminal_scope_still_allows_arbitrary_local_commands():
    p=Policy(Scope('authorized.com'))
    for command in ['python3 -c "print(1)"','openssl version','printf ok','bash -lc "echo hello"']:
        assert p.check('terminal.exec',{'command':command})[0] is True
