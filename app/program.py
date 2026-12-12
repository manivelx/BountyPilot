"""Program-text parser: converts pasted bounty rules into explicit authorization data.
It is intentionally conservative: only targets found in an explicit in-scope section are promoted
into authorization. Exclusions always override.
"""
import re
from urllib.parse import urlsplit

SECTION_RE = re.compile(r"(?im)^\s*(?:[0-9]+[.)]\s*)?(?:in[-\s]*scope(?:\s+(?:targets?|assets?|repositories?|systems?))?|scope|targets\s+in[-\s]*scope|authorized\s+scope|in[-\s]*scope\s+(?:source\s+)?repositories?)\s*:?.*$")
END_RE = re.compile(r"(?im)^\s*(out\s+of\s+scope|out[- ]of[- ]scope|ineligible|not\s+eligible|excluded|exclusions|what'?s\s+not\s+allowed|forbidden|blackout)\b")
URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"']+")
GIT_RE = re.compile(r"https?://(?:www\.)?(?:github\.com|gitlab\.com|bitbucket\.org)/[^\s<>()\[\]{}\"']+")
TARGET_LABEL_RE = re.compile(r"(?im)^\s*(?:authorized\s+)?(?:primary\s+)?target(?:\s+(?:url|host|domain|asset))?\s*[:=]\s*(.+?)\s*$")


def clean_url(value: str) -> str:
    value = value.strip().strip('`').rstrip('.,;)\\]')
    p = urlsplit(value)
    if not p.scheme or not p.hostname:
        return value.rstrip('/')
    path = p.path.rstrip('/') or ''
    return p._replace(path=path).geturl()


def derive_program_name(text: str) -> str:
    """Derive a useful program name from the single briefing field."""
    for line in (text or '').splitlines():
        line=re.sub(r"^\s*(?:#+|[-*])\s*", "", line).strip()
        line=re.sub(r"^(?:program|program name|target program)\s*[:\-]\s*", "", line, flags=re.I).strip()
        if line and len(line) >= 3:
            return line[:64].rstrip()
    return 'Program'


def parse_program(text: str) -> dict:
    text = text or ''
    lines = text.splitlines()
    in_scope = []
    exclusions = []
    in_scope_mode = False
    for line in lines:
        if SECTION_RE.match(line):
            in_scope_mode = True
            continue
        if in_scope_mode and END_RE.match(line):
            in_scope_mode = False
        if in_scope_mode:
            found_urls=URL_RE.findall(line)
            in_scope.extend(found_urls)
            if not found_urls:
                in_scope.extend(re.findall(r"(?<![\w.-])(?:[a-zA-Z0-9][a-zA-Z0-9.-]+\.[a-zA-Z]{2,})(?::\d+)?(?:/[^\s]*)?", line))
    # Explicit exclusion section.
    excl_mode = False
    for line in lines:
        if END_RE.match(line):
            excl_mode = True
            continue
        if excl_mode and SECTION_RE.match(line):
            excl_mode = False
        if excl_mode:
            exclusions.extend(URL_RE.findall(line))
            exclusions.extend(re.findall(r"(?<![\w.-])(?:\*\.)?[a-zA-Z0-9][a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?::\d+)?", line))
    # A clearly labelled target is explicit authorization input even when the
    # briefing does not use an "In Scope" heading. Do not infer authorization
    # from arbitrary prose or unrelated links.
    labelled_targets=[]
    for line in lines:
        m=TARGET_LABEL_RE.match(line)
        if m:
            labelled_targets.extend(URL_RE.findall(m.group(1)))
            if not URL_RE.findall(m.group(1)):
                labelled_targets.extend(re.findall(r"(?<![\w.-])(?:[a-zA-Z0-9][a-zA-Z0-9.-]+\.[a-zA-Z]{2,})(?::\d+)?(?:/[^\s]*)?",m.group(1)))
    in_scope.extend(labelled_targets)

    urls = []
    for x in in_scope:
        x = clean_url(x)
        if x and x not in urls:
            urls.append(x)
    repos = []
    for x in urls:
        if GIT_RE.match(x):
            repos.append(x)
    excluded = []
    for x in exclusions:
        x = clean_url(x)
        if x and x not in excluded:
            excluded.append(x)
    rate_bits = []
    for line in lines:
        if re.search(r"rate\s*limit|requests?\s+(?:per|each)|aggressive\s+fuzz|reasonable\s+requests?|blackout", line, re.I):
            rate_bits.append(line.strip())
    forbidden = []
    for line in lines:
        if re.search(r"do not|not allowed|prohibited|forbidden|ineligible|out of scope|no[- ]scan|no\s+automated|denial[- ]of[- ]service|dos/ddos", line, re.I):
            forbidden.append(line.strip())
    return {
        'network_scope': '\n'.join(x for x in urls if not GIT_RE.match(x)),
        'code_scope': '\n'.join(repos),
        'exclusions': '\n'.join(excluded),
        'rate_limit': '\n'.join(dict.fromkeys(rate_bits)),
        'forbidden_actions': '\n'.join(dict.fromkeys(forbidden)),
        'program_details': text,
        'parser': {'explicit_scope_section_found': bool(in_scope), 'targets_extracted': len(urls), 'labelled_target_found': bool(labelled_targets), 'warnings': ([] if in_scope else ['No explicit in-scope section or labelled target detected; no targets were auto-authorized.'])}
    }
