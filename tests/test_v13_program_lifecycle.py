"""Phase 1 behavioral tests — program archive/restore/metadata PATCH.

These execute the real endpoints against a real SQLite file and assert on actual
response bodies and database state, not source-string matches.
"""
from fastapi.testclient import TestClient


def _client(tmp_path, monkeypatch, name):
    monkeypatch.setenv('DB_PATH', str(tmp_path / name))
    import importlib
    import app.__main__ as main
    importlib.reload(main)
    return TestClient(main.app), main


def test_archive_then_restore_roundtrip(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'archive1.sqlite')
    r = c.post('/api/missions', json={'name': 'ArchiveMe', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    pid = c.get('/api/missions/' + r.json()['id']).json()['mission']['program_id']
    # Mission is BOOT and not running -> archive must succeed under the approved policy
    # (block only while non-terminal AND actually active; BOOT+not-running is the same
    # carve-out program_run already uses).
    main.store.update_state(r.json()['id'], 'COMPLETED')  # make it terminal first
    a = c.post(f'/api/programs/{pid}/archive')
    assert a.status_code == 200 and a.json()['ok'] is True
    listed = c.get('/api/programs').json()
    assert pid not in {p['id'] for p in listed}, "archived program must not appear in default list"
    archived_listed = c.get('/api/programs?archived=1').json()
    assert pid in {p['id'] for p in archived_listed}
    rest = c.post(f'/api/programs/{pid}/restore')
    assert rest.status_code == 200 and rest.json()['ok'] is True
    listed_again = c.get('/api/programs').json()
    assert pid in {p['id'] for p in listed_again}, "restored program must reappear in default list"


def test_archive_blocked_while_mission_non_terminal(tmp_path, monkeypatch):
    """The approved policy is: block archiving until ALL missions are terminal, full stop —
    no BOOT exemption was authorized for archiving (that carve-out exists only in
    program_run's mission-CREATION guard, a different operation). This mirrors
    delete_program's exact guard (store.py: terminal = COMPLETED/FAILED/CANCELLED only,
    confirmed by reading delete_program's own code), so BOOT correctly still blocks here."""
    c, main = _client(tmp_path, monkeypatch, 'archive2.sqlite')
    r = c.post('/api/missions', json={'name': 'Blocker', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    pid = c.get('/api/missions/' + r.json()['id']).json()['mission']['program_id']
    # Still BOOT, never started -> still non-terminal -> archive must be BLOCKED.
    blocked = c.post(f'/api/programs/{pid}/archive')
    assert blocked.json() == {'ok': False, 'error': 'MISSION_STILL_ACTIVE'}
    # Now make the mission terminal and confirm archiving succeeds.
    main.store.update_state(r.json()['id'], 'CANCELLED')
    allowed = c.post(f'/api/programs/{pid}/archive')
    assert allowed.json()['ok'] is True


def test_archived_flag_survives_engine_mission_state_updates(tmp_path, monkeypatch):
    """Regression test for the defect caught before implementation: programs.state is
    overwritten by update_program_run() on every mission transition. archived_at must be a
    wholly separate column that those calls never touch."""
    c, main = _client(tmp_path, monkeypatch, 'archive3.sqlite')
    r = c.post('/api/missions', json={'name': 'StaysArchived', 'goal': 'Authorized test',
                                       'network_scope': '127.0.0.1', 'autopilot': False})
    mid = r.json()['id']
    pid = c.get('/api/missions/' + mid).json()['mission']['program_id']
    main.store.update_state(mid, 'COMPLETED')
    assert c.post(f'/api/programs/{pid}/archive').json()['ok'] is True
    # Simulate exactly what the engine does on a mission state transition.
    main.store.update_program_run(pid, mid, 'ACTIVE')
    main.store.update_program_run(pid, mid, 'WAITING_FOR_OPERATOR')
    p = main.store.get_program(pid)
    assert p['archived_at'] is not None, "archived_at must not be clobbered by update_program_run"
    assert pid not in {x['id'] for x in c.get('/api/programs').json()}


def test_patch_program_updates_metadata_only(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'patch1.sqlite')
    r = c.post('/api/programs', json={'name': 'Old Name', 'platform': 'HackerOne',
                                       'program_details': 'In Scope\nexample.com', 'autopilot': False})
    pid = r.json()['program_id']
    before = c.get('/api/programs/' + pid).json()['scope_revision']['version']
    patched = c.patch(f'/api/programs/{pid}', json={'name': 'New Name', 'platform': 'Bugcrowd',
                                                      'program_url': 'https://bugcrowd.com/x'})
    assert patched.status_code == 200 and patched.json()['ok'] is True
    p = c.get('/api/programs/' + pid).json()
    assert p['program']['name'] == 'New Name'
    assert p['program']['platform'] == 'Bugcrowd'
    after = p['scope_revision']['version']
    assert after == before, "metadata PATCH must not create a new scope_revision"


def test_patch_program_rejects_scope_fields():
    pass  # covered below with a real client; kept separate for clarity of intent


def test_patch_program_rejects_scope_fields_real(tmp_path, monkeypatch):
    c, main = _client(tmp_path, monkeypatch, 'patch2.sqlite')
    r = c.post('/api/programs', json={'name': 'X', 'program_details': 'In Scope\nexample.com', 'autopilot': False})
    pid = r.json()['program_id']
    resp = c.patch(f'/api/programs/{pid}', json={'network_scope': 'evil.example.com'})
    assert resp.json()['ok'] is False
    assert resp.json()['error'] == 'USE_REVISIONS_ENDPOINT_FOR_SCOPE_FIELDS'
    p = c.get('/api/programs/' + pid).json()
    assert 'evil.example.com' not in (p['scope_revision']['network_scope'] or '')


def test_default_programs_list_unchanged_for_v12_callers(tmp_path, monkeypatch):
    """A v12 frontend calling GET /api/programs with no new query params must see
    identical behavior to before this phase — archived=0 is the implicit default."""
    c, main = _client(tmp_path, monkeypatch, 'compat1.sqlite')
    c.post('/api/missions', json={'name': 'Plain', 'goal': 'Authorized test',
                                   'network_scope': '127.0.0.1', 'autopilot': False})
    r1 = c.get('/api/programs').json()
    r2 = c.get('/api/programs?archived=0').json()
    assert r1 == r2
    assert len(r1) == 1


def test_program_only_creation_has_zero_missions(tmp_path, monkeypatch):
    """Closes the one part of Finding 1 that D2 did not cover: POST /api/programs and
    POST /api/missions both call eng.create() unconditionally (confirmed by reading
    their source), so neither can create a bare program with zero missions. This new
    endpoint can."""
    c, main = _client(tmp_path, monkeypatch, 'bare1.sqlite')
    r = c.post('/api/programs/bare', json={'name': 'BareCo', 'platform': 'HackerOne',
                                            'program_details': 'In Scope\nbareco.io',
                                            'network_scope': 'bareco.io'})
    assert r.status_code == 200 and r.json()['ok'] is True
    pid = r.json()['program_id']
    detail = c.get(f'/api/programs/{pid}').json()
    assert detail['program']['id'] == pid
    assert detail['runs'] == [], "a bare-created program must have zero missions"
    assert detail['scope_revision']['network_scope'] == 'bareco.io'
    # Existing routes remain completely unchanged: they still create an implicit mission.
    r2 = c.post('/api/programs', json={'name': 'OldWay', 'program_details': 'In Scope\nx.io',
                                        'network_scope': 'x.io', 'autopilot': False})
    assert 'program_id' in r2.json(), r2.json()
    pid2 = r2.json()['program_id']
    detail2 = c.get(f'/api/programs/{pid2}').json()
    assert len(detail2['runs']) == 1, "existing POST /api/programs behavior must be unchanged (still creates a mission)"
