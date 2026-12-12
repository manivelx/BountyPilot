from urllib.parse import urlparse, urlunparse
import ipaddress, re, os, ntpath, posixpath

class Scope:
    """Deterministic authorization model. Network and source/code scope remain separate."""
    def __init__(self, network='', code='', exclusions=''):
        self.network_raw=network or ''; self.code_raw=code or ''; self.exclusions_raw=exclusions or ''
        self.hosts=set(); self.urls=set(); self.ports=set(); self.repo_urls=set(); self.paths=set(); self.authorized_local_paths=set(); self.excluded_hosts=set(); self.excluded_urls=set()
        self._parse_network(); self._parse_code(); self._parse_exclusions()
    def _lines(self,text): return [x.strip().strip('`').rstrip(',') for x in re.split(r'[\n,;]+',text or '') if x.strip()]
    def _canonical_url(self,x):
        try:
            p=urlparse(x.strip());
            if not p.scheme or not p.hostname:return x.rstrip('/')
            return urlunparse((p.scheme.lower(),p.netloc.lower(),p.path.rstrip('/') or '',p.params,p.query,p.fragment))
        except Exception:return x.rstrip('/')
    def _host(self,x):
        x=x.strip().lower()
        if x.startswith(('http://','https://')): x=urlparse(x).hostname or ''
        if x.startswith('['):return x.split(']',1)[0][1:]
        x=x.split('/')[0]
        if x.count(':')==1 and x.rsplit(':',1)[1].isdigit(): x=x.rsplit(':',1)[0]
        return x.rstrip('.')
    def _parse_network(self):
        for x in self._lines(self.network_raw):
            low=x.lower()
            if low.startswith(('exclude:','out:')): self._add_exclusion(x.split(':',1)[1]); continue
            if x.startswith(('http://','https://')):
                p=urlparse(self._canonical_url(x)); h=(p.hostname or '').lower()
                canonical=self._canonical_url(x); self.urls.add(canonical)
                # Network scope is host/domain based. A URL copied from a program
                # brief may contain a path, query, or trailing slash, but those are
                # observations beneath the authorized host, not a path allowlist.
                # Keep the URL for provenance while authorizing the hostname.
                if h: self.hosts.add(h)
                if p.port:self.ports.add(p.port)
            else:
                try:
                    self.hosts.add(str(ipaddress.ip_network(x,strict=False)))
                    continue
                except ValueError:pass
                token=x.split('/',1)[0]
                if ':' in token and token.rsplit(':',1)[1].isdigit(): h,port=token.rsplit(':',1); self.hosts.add(h.lower()); self.ports.add(int(port))
                else:self.hosts.add(token.lower().rstrip('.'))
    def _parse_code(self):
        for x in self._lines(self.code_raw):
            if x.startswith(('git+','https://github.com/','https://gitlab.com/','https://bitbucket.org/')) or x.endswith('.git'): self.repo_urls.add(self._canonical_url(x))
            elif x.startswith(('/','./','~/','C:\\','D:\\')): self.paths.add(x.rstrip('/'))
    def _add_exclusion(self,x):
        x=x.strip(); c=self._canonical_url(x)
        if c.startswith(('http://','https://')): self.excluded_urls.add(c)
        else:self.excluded_hosts.add(self._host(x))
    def _parse_exclusions(self):
        for x in self._lines(self.exclusions_raw): self._add_exclusion(x)
    def _match_host(self,h,a):
        h=h.lower().rstrip('.'); a=a.lower().rstrip('.')
        if a.startswith('*.'): return h.endswith(a[1:]) and h != a[2:]
        try:return ipaddress.ip_address(h) in ipaddress.ip_network(a,strict=False)
        except Exception:return h==a
    def check_url(self,url):
        try:p=urlparse(self._canonical_url(url)); h=(p.hostname or '').lower()
        except Exception:return False,'INVALID_URL'
        if not h:return False,'INVALID_HOST'
        canonical=self._canonical_url(url)
        if any(self._match_host(h,x) for x in self.excluded_hosts):return False,'EXCLUDED'
        for excluded in self.excluded_urls:
            ep=urlparse(excluded)
            if ep.scheme==p.scheme and ep.netloc==p.netloc:
                base=ep.path.rstrip('/')
                if (p.path==base or p.path.startswith(base+'/') or not base) and (not ep.query or ep.query==p.query):return False,'EXCLUDED'
        # Authorization is host/domain based. Every path, query, fragment, and
        # API route below an authorized host is covered; a trailing slash never
        # changes the authorization result. Subdomains require their own scope
        # entry (for example *.example.com) unless explicitly listed.
        host_matches=any(self._match_host(h,a) for a in self.hosts)
        if not host_matches:return False,'HOST_OR_URL_OUT_OF_SCOPE'
        return True,'IN_SCOPE'
    def check_host(self,host):
        h=self._host(host)
        if any(self._match_host(h,x) for x in self.excluded_hosts):return False,'EXCLUDED'
        ok=any(self._match_host(h,a) for a in self.hosts)
        return ok, 'IN_SCOPE' if ok else 'HOST_OUT_OF_SCOPE'
    def authorize_local_path(self,path):
        self.authorized_local_paths.add(path.rstrip('/'))
    def check_path(self,path):
        windows=bool(re.match(r'^[A-Za-z]:[\\/]',str(path)))
        module=ntpath if windows else posixpath
        def canonical(value):
            normalized=module.normcase(module.normpath(os.path.expanduser(str(value))))
            # Resolve symlinks only in the actual execution host's path dialect.
            return os.path.realpath(normalized) if windows==(os.name=='nt') else normalized
        target=canonical(path)
        for root in list(self.paths)+list(self.authorized_local_paths):
            try:
                base=canonical(root)
                if module.commonpath([target,base])==base:return True,'PATH_IN_SCOPE'
            except ValueError:continue
        return False,'PATH_OUT_OF_SCOPE'
    def check_repo(self,repo):
        if not self.repo_urls and not self.paths and not self.authorized_local_paths:return False,'NO_CODE_SCOPE_DECLARED'
        r=self._canonical_url(repo).rstrip('/')
        if any(r==x.rstrip('/') for x in self.repo_urls):return True,'REPO_IN_SCOPE'
        if not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*://',repo) and self.check_path(repo)[0]:return True,'PATH_IN_SCOPE'
        return False,'REPO_OUT_OF_SCOPE'
    def summary(self):return {'network':{'hosts':sorted(self.hosts),'urls':sorted(self.urls),'ports':sorted(self.ports),'exclusions':sorted(self.excluded_hosts),'excluded_urls':sorted(self.excluded_urls)},'code':{'repos':sorted(self.repo_urls),'paths':sorted(self.paths),'discovered_authorized_paths':sorted(self.authorized_local_paths)}}
