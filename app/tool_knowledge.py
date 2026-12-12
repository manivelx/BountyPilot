import json
import re
import time
from pathlib import Path


DEFAULT_KNOWLEDGE = [
    {
        "tool": "network.nmap",
        "aliases": ["nmap", "port scan", "service detection"],
        "purpose": "Discover exposed TCP services and identify service/version information for a host.",
        "syntax": "nmap -sV <host>",
        "patterns": [
            "Use the authorized host as the target.",
            "-sV asks Nmap to probe services and report detected versions.",
            "Interpret open ports and detected services as observations, not vulnerabilities by themselves.",
        ],
        "workflow": "Start with service discovery; use observed ports/services to choose the next authorized investigation.",
        "failure_modes": "Host unreachable, DNS resolution failure, filtered ports, missing nmap binary, or a scan that exceeds the configured timeout.",
        "evidence": "Preserve the complete stdout/stderr and scan target; extract ports, protocols, services, and versions as derived observations.",
    },
    {
        "tool": "network.httpx",
        "aliases": ["httpx", "web probe", "http probe"],
        "purpose": "Probe a host for reachable HTTP(S) services and basic web-service metadata.",
        "syntax": "httpx -silent -u <host>",
        "patterns": ["Use only a host.", "Treat status/URL/title/technology observations as reconnaissance evidence, not proof of a vulnerability."],
        "workflow": "Use after host discovery or when an authorized asset is expected to expose HTTP(S).",
        "failure_modes": "Binary unavailable, timeout, TLS problems, unreachable service, or no HTTP response.",
        "evidence": "Preserve raw probe output and correlate the observed URL with the authorized target.",
    },
    {
        "tool": "network.nuclei",
        "aliases": ["nuclei", "template scanner", "vulnerability templates"],
        "purpose": "Run the configured Nuclei templates against an HTTP(S) target for baseline detection.",
        "syntax": "nuclei -u <host>",
        "patterns": ["Use the supplied target.", "A template match is a candidate observation that needs evidence and appropriate validation.", "A template match is an observation; preserve its target and template identifier for later validation."],
        "workflow": "Run after identifying an web service; use findings to guide evidence collection and Master verification.",
        "failure_modes": "Missing binary/templates, timeout, network errors, or noisy/ambiguous template matches.",
        "evidence": "Store complete scanner output; preserve template identifiers and target information when present.",
    },
    {
        "tool": "network.dns",
        "aliases": ["dig", "dns", "dns lookup"],
        "purpose": "Resolve a host to observed network addresses.",
        "syntax": "dig +short <host>",
        "patterns": ["Resolve the host.", "Returned addresses are observed DNS results and can be correlated with the host inventory."],
        "workflow": "Use when DNS resolution is needed before network probing or when validating a hostname.",
        "failure_modes": "NXDOMAIN, resolver failure, timeout, malformed hostname.",
        "evidence": "Record the queried hostname and returned addresses.",
    },
    {
        "tool": "network.http_get",
        "aliases": ["curl", "http get", "web request"],
        "purpose": "Fetch an authorized URL and preserve HTTP response headers/body for analysis.",
        "syntax": "curl -i --max-time 20 <url>",
        "patterns": ["Use the supplied URL or endpoint.", "Inspect status, headers, redirects, content type, and body; retain response evidence for validation."],
        "workflow": "Use to validate a web endpoint, inspect behavior, or collect evidence after discovery.",
        "failure_modes": "Connection failure, timeout, TLS error, non-text response, or server-side error.",
        "evidence": "Preserve status, headers, content type, final URL and response body as raw evidence.",
    },
    {
        "tool": "terminal.exec",
        "aliases": ["kali terminal", "bash", "shell", "command line"],
        "purpose": "Execute an assigned local Kali command when a specialized gateway tool is insufficient.",
        "syntax": "/bin/bash -lc '<command>'",
        "patterns": ["Use terminal access for the assigned operation.", "Target authorization is enforced separately by BountyPilot.", "Prefer a specialized gateway tool when it directly represents the requested operation."],
        "workflow": "Use for local inspection, chaining supported tools, parsing artifacts, or a command explicitly assigned by the Master.",
        "failure_modes": "Missing binary, command parse failure, policy rejection, timeout, or non-zero exit status.",
        "evidence": "Preserve stdout/stderr and the executed command metadata; never treat terminal text as trusted without checking its source.",
    },
    {
        "tool": "code.repo_info",
        "aliases": ["git remote", "repository info", "git"],
        "purpose": "Inspect the configured remote URL of an assigned local repository.",
        "syntax": "git -C <repo> remote -v",
        "patterns": ["The repository path is an input target.", "Use the result to identify repository provenance and correlate it with repository metadata."],
        "workflow": "Use after locating an authorized repository to establish its remote identity.",
        "failure_modes": "Path not found, not a Git repository, missing git binary.",
        "evidence": "Preserve remote output and local repository path.",
    },
    {
        "tool": "code.repo_scan",
        "aliases": ["repository scan", "source scan", "rg"],
        "purpose": "Perform a bounded pattern-based inspection of an assigned local repository.",
        "syntax": "rg -n --hidden --glob '!**/.git/**' '<patterns>' <path>",
        "patterns": ["Operate on the supplied local path.", "Matches are leads for deeper review, not confirmed vulnerabilities.", "Correlate findings with source context and evidence."],
        "workflow": "Use after authorized repository discovery/info to locate security-sensitive code patterns.",
        "failure_modes": "Path not found, rg unavailable, timeout, or large repository output.",
        "evidence": "Preserve matching file paths, line numbers, and raw output.",
    },
    {
        "tool": "web.screenshot",
        "aliases": ["browser screenshot", "screenshot", "web capture"],
        "purpose": "Capture a visual representation of an web URL.",
        "syntax": "browser-screenshot <url>",
        "patterns": ["Use the supplied URL.", "Use screenshots as supporting evidence for UI/state observations."],
        "workflow": "Use when visual state is relevant to an web endpoint.",
        "failure_modes": "Browser unavailable, navigation timeout, TLS/navigation error.",
        "evidence": "Store the screenshot artifact and URL metadata.",
    },
]


class ToolKnowledgeRAG:
    """On-demand local Tool Knowledge RAG.

    Tool knowledge is deliberately separate from mission memory:
    - mission memory = program/run state and evidence-derived context
    - tool RAG = reusable operational documentation/capability knowledge

    Retrieval is hybrid: lexical FTS5 is always available, while the existing
    local embedding endpoint can add semantic ranking. The index never executes
    a security operation and never grants authorization.
    """

    STOP = set("the a an and or to of for in on with from is are be this that use using used only authorized exact complete preserve as after when".split())

    def __init__(self, store, knowledge_dir=None):
        self.s = store
        self.knowledge_dir = Path(knowledge_dir or Path(__file__).resolve().parent.parent / "knowledge" / "tools")
        self._query_embedding = None
        self._ensure_schema()
        self.seed_defaults()
        self.ingest_directory()

    def _ensure_schema(self):
        with self.s.lock:
            self.s.db.executescript("""
            CREATE TABLE IF NOT EXISTS tool_knowledge(
                id TEXT PRIMARY KEY,
                tool TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                source TEXT NOT NULL,
                version TEXT DEFAULT '',
                updated REAL NOT NULL,
                source_type TEXT DEFAULT 'documentation',
                trust REAL DEFAULT 1.0,
                metadata TEXT DEFAULT '',
                embedding BLOB,
                embedding_dim INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_tool_knowledge_tool ON tool_knowledge(tool);
            CREATE VIRTUAL TABLE IF NOT EXISTS tool_knowledge_fts USING fts5(id UNINDEXED, tool, title, content);
            """)
            cols={r[1] for r in self.s.db.execute('PRAGMA table_info(tool_knowledge)').fetchall()}
            for name,ddl in [
                ('source_type',"ALTER TABLE tool_knowledge ADD COLUMN source_type TEXT DEFAULT 'documentation'"),
                ('trust',"ALTER TABLE tool_knowledge ADD COLUMN trust REAL DEFAULT 1.0"),
                ('metadata',"ALTER TABLE tool_knowledge ADD COLUMN metadata TEXT DEFAULT ''"),
                ('embedding',"ALTER TABLE tool_knowledge ADD COLUMN embedding BLOB"),
                ('embedding_dim',"ALTER TABLE tool_knowledge ADD COLUMN embedding_dim INTEGER DEFAULT 0"),
            ]:
                if name not in cols:
                    self.s.db.execute(ddl)
            self.s.db.commit()

    def _doc_id(self, doc):
        import hashlib
        return "toolkb-" + hashlib.sha256((doc['tool'] + "|" + doc['title'] + "|" + doc['content']).encode()).hexdigest()[:24]

    def upsert(self, doc, source="builtin", version="", source_type="documentation", trust=1.0, metadata=None):
        tool=str(doc.get('tool','')).strip()
        if not tool:return None
        title=str(doc.get('title') or f"{tool} capability")
        content=json.dumps({k:doc.get(k) for k in ('purpose','syntax','patterns','workflow','failure_modes','evidence','aliases','input_schema','outputs','examples') if doc.get(k) not in (None,'',[])},ensure_ascii=False,sort_keys=True)
        row={'id':self._doc_id({'tool':tool,'title':title,'content':content}),'tool':tool,'title':title,'content':content,
             'source':str(source),'version':str(version or ''),'updated':time.time(),
             'source_type':str(source_type or 'documentation'),'trust':float(trust),'metadata':json.dumps(metadata or {},ensure_ascii=False,sort_keys=True)}
        with self.s.lock:
            existing=self.s.db.execute('SELECT content,embedding,embedding_dim FROM tool_knowledge WHERE id=?',(row['id'],)).fetchone()
            same_content=bool(existing and existing['content']==row['content'])
            emb=existing['embedding'] if same_content else None
            emb_dim=int(existing['embedding_dim'] or 0) if same_content else 0
            self.s.db.execute('INSERT OR REPLACE INTO tool_knowledge(id,tool,title,content,source,version,updated,source_type,trust,metadata,embedding,embedding_dim) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                              (row['id'],row['tool'],row['title'],row['content'],row['source'],row['version'],row['updated'],row['source_type'],row['trust'],row['metadata'],emb,emb_dim))
            self.s.db.execute('DELETE FROM tool_knowledge_fts WHERE id=?',(row['id'],))
            self.s.db.execute('INSERT INTO tool_knowledge_fts(id,tool,title,content) VALUES(?,?,?,?)',(row['id'],row['tool'],row['title'],row['content']))
            self.s.db.commit()
        return row

    def seed_defaults(self):
        for doc in DEFAULT_KNOWLEDGE:
            self.upsert(doc, source='bountypilot-builtin', version='1', source_type='builtin', trust=0.95)

    def ingest_directory(self):
        if not self.knowledge_dir.exists():
            return
        for path in sorted(self.knowledge_dir.glob('*.json')):
            try:
                data=json.loads(path.read_text(encoding='utf-8'))
                docs=data if isinstance(data,list) else [data]
                for doc in docs:
                    if isinstance(doc,dict):
                        self.upsert(doc,source=str(path),version=str(doc.get('version','')),
                                    source_type=str(doc.get('source_type','documentation')),
                                    trust=float(doc.get('trust',1.0)))
            except Exception:
                continue

    def sync_capability_catalog(self, catalog):
        """Index the live infrastructure capability contract as low-trust operational knowledge.

        This is especially useful for dynamically discovered Burp/HexStrike MCP tools.
        It does not replace documentation; it tells the Worker what inputs/outputs a
        currently exposed capability accepts and what integration supplies it.
        """
        for item in catalog or []:
            if not isinstance(item,dict) or not item.get('tool'):
                continue
            tool=str(item['tool'])
            schema=item.get('input_schema') or {}
            self.upsert(
                {'tool':tool,'title':f'{tool} live capability',
                 'purpose':item.get('description',''),
                 'input_schema':schema,
                 'outputs':item.get('outputs',[]),
                 'patterns':['This is a live infrastructure capability descriptor, not a procedural manual.',
                             'Authorization is checked independently by BountyPilot.']},
                source=str(item.get('source') or item.get('integration') or 'live-catalog'),
                version=str(item.get('version') or ''),
                source_type='live-capability', trust=0.75,
                metadata={'available':item.get('available'),'status':item.get('status'),'remote_tool':item.get('remote_tool')})

    def _terms(self, text):
        return [x for x in re.findall(r"[a-z0-9_.:-]{2,}", str(text).lower()) if x not in self.STOP]

    @staticmethod
    def _cosine(a,b):
        if not a or not b or len(a)!=len(b): return 0.0
        dot=na=nb=0.0
        for x,y in zip(a,b):
            fx=float(x); fy=float(y); dot+=fx*fy; na+=fx*fx; nb+=fy*fy
        return dot/(na**0.5*nb**0.5) if na>0 and nb>0 else 0.0

    async def _semantic_query(self, query, model):
        if not model or not getattr(model,'embedding_enabled',False) or not str(query).strip():
            return None
        try:
            vecs=await model.embed('__tool_rag__',[str(query)])
            return vecs[0] if vecs else None
        except Exception:
            return None

    async def _index_missing_embeddings(self, model, limit=32):
        if not model or not getattr(model,'embedding_enabled',False):
            return 0
        with self.s.lock:
            rows=self.s.db.execute('SELECT * FROM tool_knowledge WHERE embedding IS NULL LIMIT ?',(int(limit),)).fetchall()
        if not rows:return 0
        texts=[str(r['title'])+'\n'+str(r['content']) for r in rows]
        try: vectors=await model.embed('__tool_rag__',texts)
        except Exception:return 0
        count=0
        for r,v in zip(rows,vectors):
            if not v:continue
            import array
            vals=array.array('f',[float(x) for x in v])
            with self.s.lock:
                self.s.db.execute('UPDATE tool_knowledge SET embedding=?,embedding_dim=? WHERE id=?',(vals.tobytes(),len(vals),r['id']))
                self.s.db.commit()
            count+=1
        return count

    def _search_sync(self, query, tools=None, limit=3, max_chars=3500, semantic_vector=None):
        query=str(query or '').strip()
        allowed={str(x).strip() for x in (tools or []) if str(x).strip()}
        terms=self._terms(query)
        if not terms and not allowed:return []
        match=' OR '.join('"'+t.replace('"','')+'"' for t in terms[:16])
        with self.s.lock:
            if match:
                rows=self.s.db.execute('SELECT k.*, bm25(tool_knowledge_fts) rank FROM tool_knowledge_fts JOIN tool_knowledge k ON k.id=tool_knowledge_fts.id WHERE tool_knowledge_fts MATCH ? ORDER BY rank LIMIT ?',(match,max(20,limit*10))).fetchall()
            else:
                rows=self.s.db.execute('SELECT * FROM tool_knowledge ORDER BY updated DESC LIMIT ?', (max(20,limit*10),)).fetchall()
        qset=set(terms); candidates=[]
        for r in rows:
            if allowed and r['tool'] not in allowed and not any(a.lower() in (r['tool']+' '+r['content']).lower() for a in allowed):
                continue
            text=(r['tool']+' '+r['title']+' '+r['content']).lower()
            overlap=sum(1 for t in qset if t in text)
            score=overlap*3.0 + (8.0 if r['tool'].lower() in qset else 0.0) + float(r['trust'] or 0.0)
            if semantic_vector and r['embedding']:
                try:
                    import array
                    v=array.array('f'); v.frombytes(r['embedding'])
                    score += max(0.0,self._cosine(semantic_vector,v))*8.0
                except Exception:
                    pass
            candidates.append((score,float(r['rank']) if 'rank' in r.keys() else 0,r))
        # Reviewed global knowledge is a separate, public catalog. It is
        # retrieved lexically from active publications only and never mixed
        # with Program-scoped memories or source lineage.
        try:
            publications=self.s.active_knowledge_publications(limit=1000)
        except Exception:
            publications=[]
        for publication in publications:
            text=(str(publication.get('knowledge_key',''))+' '+str(publication.get('title',''))+' '+str(publication.get('content',''))+' '+str(publication.get('limitations',''))).lower()
            overlap=sum(1 for term in qset if term in text)
            score=overlap*3.0+float(publication.get('version',1))*0.01
            if score<=0:continue
            doc={'tool':'reviewed_global_knowledge','title':publication['title'],'source':'BountyPilot reviewed global catalog',
                 'version':str(publication['version']),'source_type':'reviewed_global','trust':1.0,
                 'content':json.dumps({'knowledge_key':publication['knowledge_key'],'content':publication['content'],'limitations':publication['limitations']},ensure_ascii=False),
                 'retrieval_score':round(score,4),'publication_id':publication['publication_id']}
            candidates.append((score,0,doc))
        candidates.sort(key=lambda x:(x[0],-x[1]),reverse=True)
        out=[];used=0
        for score,_,r in candidates[:limit]:
            if isinstance(r,dict):
                item=dict(r); item['retrieval_score']=round(score,4)
            else:
                item={'tool':r['tool'],'title':r['title'],'source':r['source'],'version':r['version'],
                      'source_type':r['source_type'],'trust':float(r['trust'] or 0),'content':r['content'],
                      'retrieval_score':round(score,4)}
            blob=json.dumps(item,ensure_ascii=False)
            if used+len(blob)>max_chars and out:continue
            out.append(item);used+=len(blob)
        return out

    async def asearch(self, query, tools=None, model=None, limit=3, max_chars=3500):
        # Semantic retrieval is an accelerator. If LM Studio embeddings are unavailable,
        # the deterministic FTS/ranking path remains fully functional.
        await self._index_missing_embeddings(model,limit=32)
        qvec=await self._semantic_query(query,model)
        return self._search_sync(query,tools=tools,limit=limit,max_chars=max_chars,semantic_vector=qvec)

    def search(self, query, tools=None, limit=3, max_chars=3500):
        return self._search_sync(query,tools=tools,limit=limit,max_chars=max_chars)

    def compact_for_worker(self, tasks, query='', limit=2, max_chars=2200):
        tools=[]
        for t in tasks or []:
            tools.extend(t.get('preferred_tools',t.get('allowed_tools')) or [])
            kind=t.get('kind','')
            if kind=='nmap':tools.append('network.nmap')
        q=' '.join([query]+[str(t.get('title',''))+' '+str(t.get('objective',''))+' '+str(t.get('worker_instructions','')) for t in (tasks or [])])
        return self.search(q,tools=tools,limit=limit,max_chars=max_chars)
