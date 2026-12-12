import os,time,asyncio,shlex,re
from urllib.parse import urlparse
from .scope import Scope

class Policy:
    """Mechanical authorization gate.

    This layer does not decide which security tools are appropriate. It answers
    one question: does every target represented by this request belong to the
    stored program authorization? Tool selection/strategy stays with Master and
    Worker. Tool implementation/availability stays with the gateway.
    """
    TARGET_KEYS=('url','urls','target_url','base_url','host','hosts','hostname','domain','domains','target','targets','site','site_url','asset','ip','address','proxy','proxy_url','callback_url','destination','_bountypilot_target')
    # Literal-only parsing cannot identify a shell destination produced at run
    # time. Surface that target ambiguity for operator clarification when the
    # request has no explicit target context. This does not filter commands or
    # binaries by name.
    _DYNAMIC_SHELL_VALUE=re.compile(r'(?<!\\)(?:\$\{[^}]*\}|\$\([^\r\n]*?\)|`[^`]*`|\$[A-Za-z_][A-Za-z0-9_]*)')

    def __init__(self,scope,config=None):
        self.scope=scope; self.config=config or {}
        self.rps=max(0.1,float(os.getenv('REQUESTS_PER_SECOND','1'))); self.last=0.0

    def check(self,tool,args):
        args=args or {}
        if tool=='knowledge.search':
            return True,'KNOWLEDGE_SEARCH_LOCAL_ONLY'

        # The policy deliberately has no tool allow/deny list. A request may use
        # any tool implemented by the gateway; only its represented target(s) are
        # checked here. Unknown/unavailable tools are handled by the gateway.
        if tool=='terminal.exec':
            return self._check_terminal_request(args)
        if tool in {'code.repo_info','code.repo_discover','code.repo_scan'}:
            return self._check_code_request(tool,args)
        return self._check_network_or_external_request(args)

    def _check_network_or_external_request(self,args):
        values=[]
        def collect(obj):
            if isinstance(obj,dict):
                for key,value in obj.items():
                    if isinstance(value,(dict,list)):collect(value)
                    elif key in self.TARGET_KEYS and value and str(value).strip() not in values:values.append(str(value).strip())
                    if key in self.TARGET_KEYS and isinstance(value,list):
                        values.extend(str(x).strip() for x in value if isinstance(x,(str,int)))
            elif isinstance(obj,list):
                for value in obj:collect(value)
        collect(args)
        if not values:
            return False,'TARGET_REQUIRED'
        contract_target=str(args.get('_bountypilot_contract_target') or '').strip()
        if contract_target:
            for value in values:
                if not self._target_within_contract(value,contract_target):
                    return False,'WORK_PACKAGE_TARGET_MISMATCH'
        for value in values:
            ok,reason=self._check_target(value)
            if not ok:return False,reason
        return True,'TARGET_AUTHORIZED'

    @staticmethod
    def _target_within_contract(value,contract_target):
        value=str(value or '').strip(); contract_target=str(contract_target or '').strip()
        if not value or not contract_target:return False
        is_path=lambda text:text.startswith(('/','./','~/','C:\\','D:\\'))
        is_repo=lambda text:text.startswith(('git+','git@','ssh://')) or any(host in text for host in ('github.com/','gitlab.com/','bitbucket.org/')) or text.endswith('.git')
        if is_path(value) or is_path(contract_target):
            return Scope('',contract_target,'').check_path(value)[0]
        if is_repo(value) or is_repo(contract_target):
            return Scope('',contract_target,'').check_repo(value)[0]
        scope=Scope(contract_target,'','')
        if value.startswith(('http://','https://')):return scope.check_url(value)[0]
        return scope.check_host(value)[0]

    def _check_code_request(self,tool,args):
        if tool=='code.repo_scan':
            path=str(args.get('path') or args.get('_bountypilot_target') or '').strip()
            if not path:return False,'TARGET_REQUIRED'
            contract_target=str(args.get('_bountypilot_contract_target') or '').strip()
            if contract_target and not self._target_within_contract(path,contract_target):return False,'WORK_PACKAGE_TARGET_MISMATCH'
            # Local code paths are targets too. The stored scope may authorize a
            # checked-out path explicitly or through discovered authorized paths.
            return self.scope.check_path(path)
        repo=str(args.get('repo') or args.get('_bountypilot_target') or '').strip()
        if not repo:return False,'TARGET_REQUIRED'
        contract_target=str(args.get('_bountypilot_contract_target') or '').strip()
        if contract_target and not self._target_within_contract(repo,contract_target):return False,'WORK_PACKAGE_TARGET_MISMATCH'
        ok,reason=self.scope.check_repo(repo)
        return (True,'TARGET_AUTHORIZED') if ok else (False,f'TARGET_UNAUTHORIZED:{reason}:{repo}')

    def _check_terminal_request(self,args):
        target=str(args.get('_bountypilot_target') or args.get('target') or '').strip()
        command=str(args.get('command',''))
        if not target:
            # Local-only terminal commands have no external target to authorize.
            # External targets embedded in the command are still checked below.
            if self._DYNAMIC_SHELL_VALUE.search(command):
                return False,'TARGET_CLARIFICATION_REQUIRED'
            return self._check_terminal_embedded_targets(command,contract_target=str(args.get('_bountypilot_contract_target') or ''))
        ok,reason=self._check_target(target)
        if not ok:return False,reason
        # If the command itself contains an explicit network/repository target,
        # validate that target as well. This still checks only authorization; it
        # does not impose a command/tool allowlist.
        contract_target=str(args.get('_bountypilot_contract_target') or '').strip()
        if contract_target and not self._target_within_contract(target,contract_target):
            return False,'WORK_PACKAGE_TARGET_MISMATCH'
        ok,reason=self._check_terminal_embedded_targets(command,contract_target=contract_target)
        return (True,'TARGET_AUTHORIZED') if ok else (False,reason)

    def _check_target(self,value):
        value=value.strip()
        if value.startswith(('http://','https://')):
            return self.scope.check_url(value)
        # Repository URLs are checked against code scope before hostname scope.
        if value.startswith(('git+','git@','ssh://')) or 'github.com/' in value or 'gitlab.com/' in value or 'bitbucket.org/' in value:
            return self.scope.check_repo(value)
        # Local absolute paths are code targets.
        if value.startswith(('/','./','~/','C:\\','D:\\')):
            return self.scope.check_path(value)
        return self.scope.check_host(value)

    def _check_terminal_embedded_targets(self,command,contract_target=''):
        """Check literal external targets anywhere in an arbitrary shell command.

        terminal.exec remains intentionally unrestricted: this is not a tool/binary
        allowlist. The deterministic layer only looks for literal network targets
        represented in the command and verifies those targets against program scope.
        Dynamic destinations resolved only at runtime (for example a hostname stored
        in a file or produced by a command substitution) cannot be proven from text
        alone and remain a best-effort boundary.
        """
        try:
            toks=shlex.split(command,posix=True)
        except Exception:
            return False,'TERMINAL_COMMAND_PARSE_ERROR'

        url_re=re.compile(r'https?://[^\s\"\'<>]+',re.I)
        ipv4_re=re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?![\w.])')
        bracket_ipv6_re=re.compile(r'\[[0-9A-Fa-f:]+\](?::\d{1,5})?')
        host_re=re.compile(r'(?<![\w.-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}(?::\d{1,5})?(?![\w.-])')
        localhost_re=re.compile(r'(?<![\w.-])localhost(?::\d{1,5})?(?![\w.-])',re.I)

        code_tlds={'py','js','ts','tsx','jsx','json','yaml','yml','xml','html','htm','css','txt','md','sh','bash','zsh','fish','go','rs','java','class','c','h','cpp','hpp','rb','php','get','post','put','patch','delete','head','options','request','requests','urlopen','connect','send','recv','execute','exec','run','call','format','join','split'}
        def candidates(text):
            found=[]
            for pattern in (url_re,bracket_ipv6_re,ipv4_re,host_re,localhost_re):
                for m in pattern.finditer(text):
                    value=m.group(0).rstrip('.,;)]}')
                    if pattern is host_re:
                        tld=value.rsplit('.',1)[-1].split(':',1)[0].lower()
                        if tld in code_tlds:
                            continue
                    if value and value not in found:
                        found.append(value)
            return found

        checked=set()
        for token in toks:
            repo_candidates=[]
            if token.startswith(('git@','ssh://','git+')) or any(host in token for host in ('github.com/','gitlab.com/','bitbucket.org/')):
                repo_candidates.append(token.rstrip('.,;'))
            for candidate in repo_candidates:
                if candidate in checked:
                    continue
                checked.add(candidate)
                ok,why=self.scope.check_repo(candidate)
                if not ok:
                    return False,why
            for candidate in candidates(token):
                if candidate in checked:
                    continue
                checked.add(candidate)
                if contract_target and not self._target_within_contract(candidate,contract_target):
                    return False,'WORK_PACKAGE_TARGET_MISMATCH'
                if candidate.startswith(('http://','https://')):
                    ok,why=self.scope.check_url(candidate)
                else:
                    ok,why=self.scope.check_host(candidate)
                if not ok:
                    return False,why
        return True,'TARGETS_AUTHORIZED'

    def decision(self,tool,args):
        allowed, reason = self.check(tool,args)
        return {'allowed': bool(allowed), 'status': 'authorized' if allowed else 'requires_operator', 'reason': reason, 'tool': tool}

    async def pace(self):
        now=time.monotonic(); wait=max(0,(1/self.rps)-(now-self.last))
        if wait: await asyncio.sleep(wait)
        self.last=time.monotonic()
