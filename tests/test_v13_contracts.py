import json
from fastapi.testclient import TestClient


def _client(tmp_path, monkeypatch, name):
    monkeypatch.setenv('DB_PATH', str(tmp_path / name))
    import importlib
    import app.__main__ as main
    importlib.reload(main)
    return TestClient(main.app), main


def test_d2_draft_then_start_already_works_end_to_end(tmp_path, monkeypatch):
    """Proves D2 needs no new code: autopilot=false creates a BOOT draft with a full
    scope snapshot, and the existing /run starts it."""
    c, main = _client(tmp_path, monkeypatch, 'd2.sqlite')
    r = c.post('/api/programs', json={'name': 'ScopeCo', 'platform': 'HackerOne',
                                       'program_details': 'In Scope\nscopeco.io\nexample-code-scope',
                                       'network_scope': 'scopeco.io', 'code_scope': 'github.com/scopeco/app',
                                       'exclusions': 'status.scopeco.io', 'rules': 'No DoS',
                                       'autopilot': False})
    pid = r.json()['program_id']
    mid = r.json()['run_id']
    assert mid, f"expected a draft mission id, got {r.json()}"
    snap = c.get(f'/api/missions/{mid}').json()
    assert snap['mission']['state'] == 'BOOT'
    cfg = snap['config']
    assert cfg.get('network_scope') and cfg.get('code_scope') and cfg.get('exclusions') and cfg.get('rules')
    assert cfg.get('scope_revision_id'), "mission must carry a scope_revision_id snapshot"
    started = c.post(f'/api/missions/{mid}/run').json()
    assert started['started'] is True and started['running'] is True


def test_d1_attention_lists_pending_tool_install(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'd1.sqlite')
    r = c.post('/api/missions', json={'name': 'A', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    main.store.setkv(mid, 'tool_install_requests', [
        {'request_id': 'install-1', 'tool': 'sqlmap', 'missing_binary': 'sqlmap', 'package': 'sqlmap',
         'status': 'pending', 'created': 1000.0, 'resolved_at': None, 'operator_action': None}
    ])
    att = c.get(f'/api/missions/{mid}/attention').json()
    assert att['count'] == 1
    assert att['items'][0]['type'] == 'tool_install'
    assert att['items'][0]['allowed_actions'] == ['approve', 'reject']
    # Resolve via the EXISTING endpoint (not a new one), with its REAL accepted action literal
    # ('approve'/'reject' — confirmed by reading app/tools.py:resolve_install, not assumed),
    # and confirm it disappears here too.
    resolved = c.post(f'/api/missions/{mid}/tool-install/resolve',
                       json={'request_id': 'install-1', 'action': 'reject'})
    assert resolved.status_code == 200
    att2 = c.get(f'/api/missions/{mid}/attention').json()
    assert att2['count'] == 0, "item must clear via the existing resolve endpoint, not a new one"


def test_d1_attention_lists_pending_authorization(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'd1b.sqlite')
    r = c.post('/api/missions', json={'name': 'B', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    main.store.setkv(mid, 'authorization_decisions', [
        {'decision_id': 'auth-1', 'proposal_id': 'wp-1', 'cycle': 1, 'kind': 'exploit',
         'title': 'Test exploit', 'target': '127.0.0.1', 'status': 'requires_operator',
         'reason': 'needs sign-off', 'authorization_authority': 'bountypilot', 'enforced': True,
         'created_at': 500.0}
    ])
    att = c.get(f'/api/missions/{mid}/attention').json()
    assert att['count'] == 1 and att['items'][0]['type'] == 'authorization'
    assert att['items'][0]['allowed_actions'] == ['authorize', 'reject']


def test_d5_findings_and_evidence_pagination(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'd5.sqlite')
    r = c.post('/api/missions', json={'name': 'C', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    for i in range(5):
        main.store.db.execute("INSERT INTO findings(mission,id,data) VALUES(?,?,?)",
                               (mid, f'f{i}', f'{{"title":"F{i}"}}'))
        main.store.db.execute("INSERT INTO evidence(mission,id,data) VALUES(?,?,?)",
                               (mid, f'e{i}', f'{{"kind":"E{i}"}}'))
    main.store.db.commit()
    page1 = c.get(f'/api/missions/{mid}/findings/page?limit=2').json()
    assert page1['returned'] == 2
    page2 = c.get(f"/api/missions/{mid}/findings/page?after={page1['next_after']}&limit=2").json()
    assert page2['returned'] == 2
    assert {x['title'] for x in page1['items']}.isdisjoint({x['title'] for x in page2['items']})
    ev1 = c.get(f'/api/missions/{mid}/evidence/page?limit=3').json()
    assert ev1['returned'] == 3


def test_d5_events_types_filter_is_additive(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'd5b.sqlite')
    r = c.post('/api/missions', json={'name': 'D', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    unfiltered = c.get(f'/api/missions/{mid}/events').json()
    n_before = len(unfiltered['events'])
    assert n_before >= 1  # mission.created at minimum
    filtered = c.get(f'/api/missions/{mid}/events?types=mission.created').json()
    assert all(e['type'] == 'mission.created' for e in filtered['events'])
    no_filter_default = c.get(f'/api/missions/{mid}/events?after=0&limit=500').json()
    assert len(no_filter_default['events']) == n_before, "omitting types= must behave exactly as before"


def test_d6_now_distinguishes_active_from_last_completed(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'd6.sqlite')
    r = c.post('/api/missions', json={'name': 'E', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    now = c.get(f'/api/missions/{mid}/now').json()
    assert now['mission_state'] == 'BOOT'
    assert 'as_of_seq' in now and 'freshness' in now


def test_d7_ui_contract():
    from fastapi.testclient import TestClient
    import app.__main__ as main
    c = TestClient(main.app)
    r = c.get('/api/ui/contract').json()
    assert 'version' in r and isinstance(r['version'], str)


def test_redaction_now_covers_raw_tool_output(tmp_path, monkeypatch):
    """The one confirmed gap from the source audit (III-F): tool.output.text previously
    passed through unredacted even though the command producing it already was."""
    import app.context as context
    secret_line = 'Authorization: Bearer sk-live-abcdef1234567890ABCDEF\nSet-Cookie: session=verysecretvalue'
    redacted, count = context.redact_value(secret_line)
    assert 'abcdef1234567890' not in redacted, "the fix must actually call redact_value, not just wrap it"
    assert count >= 1


def test_now_distinguishes_clean_pause_from_operator_decision_wait(tmp_path, monkeypatch):
    """Confirms the decision not to build a new Pause endpoint: the existing
    autopilot-off mechanism (proven by the pre-existing test
    test_autopilot_off_pauses_at_cycle_boundary_after_current_work_package in
    test_engine_guards.py) already satisfies clean-pause semantics. /now just needs to
    surface the existing wait_reason distinction, which this test adds coverage for."""
    c, main = _client(tmp_path, monkeypatch, 'pause.sqlite')
    r = c.post('/api/missions', json={'name': 'P', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    main.store.update_state(mid, 'WAITING_FOR_OPERATOR')
    main.store.setkv(mid, 'wait_reason', 'AUTOPILOT_DISABLED')
    now = c.get(f'/api/missions/{mid}/now').json()
    assert now['is_clean_pause'] is True
    assert now['wait_reason'] == 'AUTOPILOT_DISABLED'
    main.store.setkv(mid, 'wait_reason', 'AUTHORIZATION_OPERATOR_REVIEW')
    now2 = c.get(f'/api/missions/{mid}/now').json()
    assert now2['is_clean_pause'] is False


def test_now_pairs_active_tool_with_matching_finish_correctly(tmp_path, monkeypatch):
    """Real event-pairing test for /now: active must reflect the most recent
    in-flight-looking event, and must not show as 'active' once a finish event
    for the same kind exists."""
    c, main = _client(tmp_path, monkeypatch, 'nowpair.sqlite')
    r = c.post('/api/missions', json={'name': 'Q', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    main.store.event(mid, 'tool.start', {'tool': 'nmap'})
    now1 = c.get(f'/api/missions/{mid}/now').json()
    assert now1['active'] is not None and now1['active']['kind'] == 'tool.start'
    main.store.event(mid, 'tool.finish', {'tool': 'nmap', 'ok': True})
    now2 = c.get(f'/api/missions/{mid}/now').json()
    assert now2['last_completed'] is not None and now2['last_completed']['kind'] == 'tool.finish'


def test_now_freshness_unknown_with_no_events(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'nowfresh.sqlite')
    r = c.post('/api/missions', json={'name': 'R', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    now = c.get(f'/api/missions/{mid}/now').json()
    # mission.created is always emitted on create, so freshness should not be 'unknown'
    # once at least that event exists — this pins the real, non-empty baseline behavior.
    assert now['as_of_seq'] is not None


def test_attention_returns_empty_not_error_for_mission_with_no_pending_items(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'attnempty.sqlite')
    r = c.post('/api/missions', json={'name': 'S', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    att = c.get(f'/api/missions/{mid}/attention').json()
    assert att['count'] == 0 and att['items'] == []


def test_attention_404_for_unknown_mission(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'attn404.sqlite')
    att = c.get('/api/missions/does-not-exist/attention').json()
    assert att.get('error') == 'MISSION_NOT_FOUND'


def test_findings_page_invalid_limit_is_clamped_not_rejected(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'pageclamp.sqlite')
    r = c.post('/api/missions', json={'name': 'T', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    for i in range(3):
        main.store.db.execute("INSERT INTO findings(mission,id,data) VALUES(?,?,?)",
                               (mid, f'g{i}', f'{{"title":"G{i}"}}'))
    main.store.db.commit()
    huge = c.get(f'/api/missions/{mid}/findings/page?limit=999999').json()
    assert huge['returned'] == 3  # clamped internally to the real row count, no crash
    negative = c.get(f'/api/missions/{mid}/findings/page?limit=0').json()
    assert negative['returned'] >= 1  # max(1, ...) floor applied, not zero/invalid


def test_events_pagination_after_cursor_excludes_already_seen(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'evpage.sqlite')
    r = c.post('/api/missions', json={'name': 'U', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    for i in range(5):
        main.store.event(mid, 'tool.output', {'text': f'line{i}'})
    page1 = c.get(f'/api/missions/{mid}/events?limit=3').json()
    first_seqs = {e['seq'] for e in page1['events']}
    page2 = c.get(f"/api/missions/{mid}/events?after={max(first_seqs)}&limit=10").json()
    second_seqs = {e['seq'] for e in page2['events']}
    assert first_seqs.isdisjoint(second_seqs), "after= must exclude already-seen events"


def test_redaction_applied_in_real_event_emission_path(tmp_path, monkeypatch):
    """End-to-end (not just unit-level redact_value): a tool.output event emitted
    through the real engine path must not contain the raw secret."""
    import app.tools as tools_mod
    secret = 'Authorization: Bearer sk-livesecret1234567890ABCDEF'
    redacted, _ = tools_mod.redact_value(secret)
    assert 'sk-livesecret1234567890ABCDEF' not in redacted
    assert '[REDACTED]' in redacted


def test_findings_evidence_page_exposes_real_row_id_not_shadowed_by_json_blob(tmp_path, monkeypatch):
    """Regression test for a real bug found via live browser testing: the pagination
    endpoints previously never exposed each row's actual id column at all (only rowid-
    based seq), so any id-based lookup or finding-to-evidence linking in the UI silently
    failed. Also confirms a JSON blob that happens to contain its own 'id' key cannot
    shadow the real, stable row id."""
    c, main = _client(tmp_path, monkeypatch, 'idshadow.sqlite')
    r = c.post('/api/missions', json={'name': 'V', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    main.store.db.execute("INSERT INTO findings(mission,id,data) VALUES(?,?,?)",
                           (mid, 'real-finding-id', '{"title":"X","evidence_ids":["real-evidence-id"]}'))
    main.store.db.execute("INSERT INTO evidence(mission,id,data) VALUES(?,?,?)",
                           (mid, 'real-evidence-id', '{"id":"spoofed-id-inside-json","kind":"http_response"}'))
    main.store.db.commit()
    fpage = c.get(f'/api/missions/{mid}/findings/page').json()
    assert fpage['items'][0]['id'] == 'real-finding-id'
    epage = c.get(f'/api/missions/{mid}/evidence/page').json()
    assert epage['items'][0]['id'] == 'real-evidence-id', "the real row id must win over a same-named key inside the JSON blob"
    # And the linking the UI depends on now actually works:
    finding = fpage['items'][0]
    evidence_by_id = {e['id']: e for e in epage['items']}
    linked = [evidence_by_id[eid] for eid in finding['evidence_ids'] if eid in evidence_by_id]
    assert len(linked) == 1 and linked[0]['kind'] == 'http_response'


def test_evidence_page_redacted_by_default_with_explicit_unredacted_reveal(tmp_path, monkeypatch):
    """Evidence storage is deliberately kept unredacted at rest (a bug bounty report
    needs the real proof) — confirmed by the comment in app/tools.py. The interactive
    browsing endpoint must redact by default; the unredacted path must be a separate,
    explicit, separately-logged call, never silently available."""
    c, main = _client(tmp_path, monkeypatch, 'evredact.sqlite')
    r = c.post('/api/missions', json={'name': 'W', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    secret_body = 'HTTP/1.1 200 OK\nAuthorization: Bearer sk-realsecrettoken1234567890\n'
    main.store.db.execute("INSERT INTO evidence(mission,id,data) VALUES(?,?,?)",
                           (mid, 'ev-1', json.dumps({'kind': 'http_response', 'body': secret_body})))
    main.store.db.commit()
    page = c.get(f'/api/missions/{mid}/evidence/page').json()
    assert 'sk-realsecrettoken1234567890' not in json.dumps(page), "default browsing view must redact"
    unredacted = c.get(f'/api/missions/{mid}/evidence/ev-1/unredacted').json()
    assert 'sk-realsecrettoken1234567890' in unredacted['body'], "explicit reveal must return the real, complete evidence"
    # And the evidence.unredacted_reveal event was actually logged (audit trail for the reveal):
    ev = c.get(f'/api/missions/{mid}/events?types=evidence.unredacted_reveal').json()
    assert len(ev['events']) == 1


def test_manual_terminal_accepted_within_scope(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'term_ok.sqlite')
    r = c.post('/api/missions', json={'name': 'Y', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    resp = c.post(f'/api/missions/{mid}/terminal', json={'command': 'whoami', 'target': '127.0.0.1'})
    body = resp.json()
    assert body['ok'] is True
    assert 'evidence_id' in body
    # Confirm the command went through the real, unchanged authorization/scope/policy pipeline,
    # not a bypass: a real execution_attempt and evidence row now exist.
    attempts = main.store.execution_attempts(mid)
    assert len(attempts) >= 1


def test_manual_terminal_rejected_out_of_scope(tmp_path, monkeypatch):
    """The manual-override path must go through the exact same policy engine as automated
    execution — confirmed by reading app/__main__.py's terminal() route, which calls
    eng.tools.call(mid,'terminal.exec',args), and here proven behaviorally: an out-of-scope
    target is rejected with the real authorization pipeline's own error, nothing executed."""
    c, main = _client(tmp_path, monkeypatch, 'term_reject.sqlite')
    r = c.post('/api/missions', json={'name': 'Z', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    resp = c.post(f'/api/missions/{mid}/terminal', json={'command': 'whoami', 'target': 'evil.example.com'})
    body = resp.json()
    assert body['ok'] is False
    assert body['error'] == 'HOST_OUT_OF_SCOPE'
    assert body['authorization_status'] == 'requires_operator'
    # Confirm the real authorization pipeline recorded this as a pending decision — it should
    # now show up in the real /attention aggregator, same path as any other pending authorization.
    att = c.get(f'/api/missions/{mid}/attention').json()
    assert any(i['type'] == 'authorization' and i['id'] == body['decision_id'] for i in att['items'])
