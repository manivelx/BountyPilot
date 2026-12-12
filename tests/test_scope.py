from app.scope import Scope

def test_trailing_slash_is_not_out_of_scope():
    s=Scope('https://example.com')
    assert s.check_url('https://example.com/')[0]
    assert s.check_url('https://example.com/a')[0]

def test_url_exclusion_does_not_exclude_whole_host():
    s=Scope('example.com','', 'https://example.com/admin')
    assert not s.check_url('https://example.com/admin')[0]
    assert s.check_url('https://example.com/public')[0]

def test_wildcard_requires_explicit_star():
    s=Scope('*.example.com')
    assert s.check_host('api.example.com')[0]
    assert not s.check_host('example.com')[0]

def test_path_bearing_url_scope_expands_to_the_authorized_host():
    s=Scope('https://example.com/app')
    assert s.check_url('https://example.com/app/login')[0]
    assert s.check_url('https://example.com/admin')[0]

def test_domain_scope_covers_all_paths_queries_and_api_routes():
    s=Scope('https://example.com/')
    for path in ('/','/home','/menu','/dashboard','/api/v1/users','/api/v1/users?id=1'):
        assert s.check_url('https://example.com'+path)[0], path


def test_domain_scope_from_path_bearing_brief_is_still_host_scope():
    s=Scope('https://example.com/login/')
    assert s.check_url('https://example.com/')[0]
    assert s.check_url('https://example.com/dashboard')[0]
    assert s.check_url('https://example.com/api/v2/users')[0]
    assert not s.check_url('https://other.example.com/dashboard')[0]


def test_trailing_slash_and_no_slash_are_equivalent_for_domain_scope():
    s1=Scope('example.com')
    s2=Scope('example.com/')
    for candidate in ('https://example.com','https://example.com/','https://example.com/home'):
        assert s1.check_url(candidate)[0] == s2.check_url(candidate)[0]

def test_domain_authorization_is_independent_of_application_paths():
    s=Scope('example.com')
    candidates=['https://example.com/home','https://example.com/menu','https://example.com/dashboard','https://example.com/api/v1/users','https://example.com/api/v1/users/42/profile']
    assert all(s.check_url(x)[0] for x in candidates)

def test_domain_scope_does_not_create_port_allowlist():
    s=Scope('https://example.com:8443/')
    assert s.check_url('https://example.com:443/home')[0]
    assert s.check_url('https://example.com:9443/api')[0]

def test_program_parser_accepts_explicitly_labelled_target_without_scope_heading():
    from app.program import parse_program
    p=parse_program('Target: https://example.com\nPlease test the web application.')
    assert p['network_scope']=='https://example.com'
    assert p['parser']['labelled_target_found'] is True
