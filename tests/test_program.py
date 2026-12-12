from app.program import parse_program

def test_program_parser_extracts_explicit_scope_and_repos():
    x=parse_program('In Scope Targets\nhttps://github.com/a/b\nexample.com\nIneligible Submissions\nDoS')
    assert 'https://github.com/a/b' in x['code_scope']
    assert 'example.com' in x['network_scope']
    assert x['parser']['explicit_scope_section_found']
