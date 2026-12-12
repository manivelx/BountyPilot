import sqlite3,json,time,os,threading,re,hashlib
from dataclasses import replace
from .domain import ScopeRevision,AuthorizationRecord,ExecutionGrant,ExecutionAttempt,Investigation,CoverageItem,Observation,Assertion,VerificationRecord,DecisionRecord
from .knowledge_promotion import HumanReview,PromotionCandidate,PromotionConflict,PromotionError,PublishedKnowledge,PublicationDraft,RegressionResult,RestrictedLineage
class Store:
    def __init__(self,path):
        os.makedirs(os.path.dirname(path) or '.',exist_ok=True); self.path=os.path.abspath(path); self.db=sqlite3.connect(path,check_same_thread=False,timeout=30); self.db.row_factory=sqlite3.Row; self.lock=threading.RLock(); self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA synchronous=NORMAL'); self.db.execute('PRAGMA foreign_keys=ON'); self.db.execute('PRAGMA busy_timeout=30000'); self.init()
    def init(self):
        with self.lock:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS programs(
                id TEXT PRIMARY KEY, name TEXT, goal TEXT, platform TEXT, briefing TEXT,
                config TEXT, state TEXT, active_run_id TEXT, created REAL, updated REAL
            );
            CREATE TABLE IF NOT EXISTS missions(
                id TEXT PRIMARY KEY, name TEXT, goal TEXT, scope TEXT, config TEXT,
                state TEXT, created REAL, updated REAL
            );
            CREATE TABLE IF NOT EXISTS tasks(mission TEXT,id TEXT,data TEXT,PRIMARY KEY(mission,id));
            CREATE TABLE IF NOT EXISTS evidence(mission TEXT,id TEXT,data TEXT,PRIMARY KEY(mission,id));
            CREATE TABLE IF NOT EXISTS findings(mission TEXT,id TEXT,data TEXT,PRIMARY KEY(mission,id));
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,mission TEXT,type TEXT,data TEXT,ts REAL);
            CREATE TABLE IF NOT EXISTS kv(mission TEXT,key TEXT,value TEXT,PRIMARY KEY(mission,key));
            CREATE TABLE IF NOT EXISTS memory_items(mission TEXT,program_id TEXT,memory_id TEXT PRIMARY KEY,kind TEXT,title TEXT,content TEXT,source_ids TEXT,evidence_ids TEXT,confidence REAL,updated REAL,semantic_terms TEXT,temporal_state TEXT,embedding BLOB,embedding_dim INTEGER,content_hash TEXT,layer TEXT DEFAULT 'episodic',valid_from REAL,valid_to REAL,access_count INTEGER DEFAULT 0,last_accessed REAL,contradiction_key TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS memory_links(mission TEXT,program_id TEXT,memory_id TEXT,relation TEXT,target_type TEXT,target_id TEXT,created REAL,PRIMARY KEY(memory_id,relation,target_type,target_id));
            CREATE INDEX IF NOT EXISTS idx_memory_links_target ON memory_links(target_type,target_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(memory_id UNINDEXED,kind,title,content);

            CREATE INDEX IF NOT EXISTS idx_tasks_mission ON tasks(mission);
            CREATE INDEX IF NOT EXISTS idx_evidence_mission ON evidence(mission);
            CREATE INDEX IF NOT EXISTS idx_findings_mission ON findings(mission);
            CREATE INDEX IF NOT EXISTS idx_events_mission_id ON events(mission,id);
            CREATE INDEX IF NOT EXISTS idx_memory_mission_updated ON memory_items(mission,updated DESC);
            CREATE INDEX IF NOT EXISTS idx_memory_program_updated ON memory_items(program_id,updated DESC);
            CREATE INDEX IF NOT EXISTS idx_missions_updated ON missions(updated DESC);
            CREATE TABLE IF NOT EXISTS scope_revisions(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, version INTEGER NOT NULL, network_scope TEXT, code_scope TEXT, exclusions TEXT, basis TEXT, status TEXT, created REAL
            );
            CREATE TABLE IF NOT EXISTS authorization_records(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, proposal_id TEXT, action TEXT, target TEXT, status TEXT, reason TEXT, basis TEXT, created REAL, resolved REAL
            );
            CREATE TABLE IF NOT EXISTS execution_grants(
                id TEXT PRIMARY KEY, authorization_id TEXT NOT NULL, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, action TEXT, target TEXT, scope_snapshot TEXT, status TEXT, issued REAL, expires REAL
            );
            CREATE TABLE IF NOT EXISTS execution_attempts(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, task_id TEXT, grant_id TEXT, operation TEXT, target TEXT, status TEXT, result_sha256 TEXT, error TEXT, started REAL, finished REAL
            );
            CREATE TABLE IF NOT EXISTS investigations(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, question TEXT, status TEXT, created REAL, updated REAL
            );
            CREATE TABLE IF NOT EXISTS coverage_items(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, investigation_id TEXT, task_id TEXT, title TEXT, status TEXT, created REAL, updated REAL
            );
            CREATE TABLE IF NOT EXISTS observations(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, statement TEXT, source_ids TEXT, created REAL
            );
            CREATE TABLE IF NOT EXISTS assertions(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, proposition TEXT, status TEXT, supporting_ids TEXT, contradicting_ids TEXT, assumptions TEXT, created REAL, updated REAL
            );
            CREATE TABLE IF NOT EXISTS verification_records(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, assertion_id TEXT, profile TEXT, status TEXT, reason TEXT, evidence_ids TEXT, created REAL
            );
            CREATE TABLE IF NOT EXISTS decision_records(
                id TEXT PRIMARY KEY, program_id TEXT NOT NULL, mission_id TEXT NOT NULL, decision TEXT, rationale TEXT, inputs TEXT, alternatives TEXT, created REAL
            );
            CREATE TABLE IF NOT EXISTS context_bundles(
                context_id TEXT PRIMARY KEY, program_id TEXT, mission_id TEXT NOT NULL,
                role TEXT NOT NULL, generation INTEGER NOT NULL, manifest TEXT NOT NULL,
                messages TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'prepared', created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_context_mission_role_generation
                ON context_bundles(mission_id,role,generation DESC);
            CREATE TABLE IF NOT EXISTS work_packages(
                mission_id TEXT NOT NULL, program_id TEXT, package_id TEXT NOT NULL,
                cycle INTEGER NOT NULL, state TEXT NOT NULL, objective TEXT NOT NULL DEFAULT '',
                contract TEXT NOT NULL, contract_sha256 TEXT NOT NULL,
                scope_revision_id TEXT NOT NULL DEFAULT '', authorization_revision TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL, admitted_at REAL, started_at REAL, completed_at REAL,
                result TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(mission_id,package_id)
            );
            CREATE INDEX IF NOT EXISTS idx_work_packages_program ON work_packages(program_id,created DESC);
            CREATE TABLE IF NOT EXISTS stop_journal(
                id INTEGER PRIMARY KEY AUTOINCREMENT, program_id TEXT, mission_id TEXT NOT NULL,
                epoch INTEGER NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '', created REAL NOT NULL, acknowledged REAL
            );
            -- Promotion candidates, lineage, reviews, and regression runs stay
            -- in restricted tables. Public retrieval reads only active rows
            -- from knowledge_publications, which has no lineage columns.
            CREATE TABLE IF NOT EXISTS knowledge_promotion_candidates(
                candidate_id TEXT PRIMARY KEY, knowledge_key TEXT NOT NULL,
                title TEXT NOT NULL, content TEXT NOT NULL, limitations TEXT NOT NULL DEFAULT '',
                content_sha256 TEXT NOT NULL, created REAL NOT NULL,
                source_program_id TEXT NOT NULL, source_record_ids TEXT NOT NULL,
                source_targets TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_knowledge_candidates_key
                ON knowledge_promotion_candidates(knowledge_key,created DESC);
            CREATE TABLE IF NOT EXISTS knowledge_promotion_reviews(
                candidate_id TEXT PRIMARY KEY REFERENCES knowledge_promotion_candidates(candidate_id) ON DELETE CASCADE,
                reviewer_id TEXT NOT NULL, approved INTEGER NOT NULL CHECK(approved IN (0,1)),
                reviewed REAL NOT NULL, note TEXT NOT NULL DEFAULT '',
                actor_type TEXT NOT NULL DEFAULT 'human' CHECK(actor_type='human')
            );
            CREATE TABLE IF NOT EXISTS knowledge_promotion_regressions(
                candidate_id TEXT NOT NULL REFERENCES knowledge_promotion_candidates(candidate_id) ON DELETE CASCADE,
                run_id TEXT NOT NULL, suite_id TEXT NOT NULL, passed INTEGER NOT NULL CHECK(passed IN (0,1)),
                is_synthetic INTEGER NOT NULL CHECK(is_synthetic IN (0,1)), completed REAL NOT NULL,
                PRIMARY KEY(candidate_id,run_id)
            );
            CREATE INDEX IF NOT EXISTS idx_knowledge_regressions_latest
                ON knowledge_promotion_regressions(candidate_id,is_synthetic,completed DESC);
            CREATE TABLE IF NOT EXISTS knowledge_publications(
                publication_id TEXT PRIMARY KEY, knowledge_key TEXT NOT NULL,
                version INTEGER NOT NULL CHECK(version > 0), title TEXT NOT NULL,
                content TEXT NOT NULL, limitations TEXT NOT NULL DEFAULT '',
                content_sha256 TEXT NOT NULL, created REAL NOT NULL,
                supersedes_id TEXT, status TEXT NOT NULL CHECK(status IN ('active','superseded','revoked')),
                revoked_by TEXT, revocation_reason TEXT, revoked REAL,
                UNIQUE(knowledge_key,version)
            );
            CREATE INDEX IF NOT EXISTS idx_knowledge_publications_active
                ON knowledge_publications(status,knowledge_key,version DESC);
            CREATE TABLE IF NOT EXISTS knowledge_promotion_candidate_publications(
                candidate_id TEXT NOT NULL REFERENCES knowledge_promotion_candidates(candidate_id) ON DELETE CASCADE,
                publication_id TEXT NOT NULL REFERENCES knowledge_publications(publication_id),
                created REAL NOT NULL, PRIMARY KEY(candidate_id,publication_id)
            );
            CREATE INDEX IF NOT EXISTS idx_stop_journal_mission ON stop_journal(mission_id,id);
            CREATE INDEX IF NOT EXISTS idx_authorization_mission ON authorization_records(mission_id,created);
            CREATE INDEX IF NOT EXISTS idx_grants_mission ON execution_grants(mission_id,issued);
            CREATE INDEX IF NOT EXISTS idx_attempts_mission ON execution_attempts(mission_id,started);
            CREATE INDEX IF NOT EXISTS idx_investigations_mission ON investigations(mission_id,updated);
            CREATE INDEX IF NOT EXISTS idx_coverage_mission ON coverage_items(mission_id,updated);
            CREATE INDEX IF NOT EXISTS idx_assertions_mission ON assertions(mission_id,updated);
            CREATE INDEX IF NOT EXISTS idx_verifications_mission ON verification_records(mission_id,created);
            CREATE INDEX IF NOT EXISTS idx_decisions_mission ON decision_records(mission_id,created);
            """)
            mcols=[r[1] for r in self.db.execute('PRAGMA table_info(memory_items)').fetchall()]
            if 'semantic_terms' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN semantic_terms TEXT DEFAULT ''")
            if 'temporal_state' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN temporal_state TEXT DEFAULT ''")
            if 'embedding' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN embedding BLOB")
            if 'embedding_dim' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN embedding_dim INTEGER DEFAULT 0")
            if 'content_hash' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN content_hash TEXT DEFAULT ''")
            if 'layer' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN layer TEXT DEFAULT 'episodic'")
            if 'valid_from' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN valid_from REAL")
            if 'valid_to' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN valid_to REAL")
            if 'access_count' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN access_count INTEGER DEFAULT 0")
            if 'last_accessed' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN last_accessed REAL")
            if 'contradiction_key' not in mcols: self.db.execute("ALTER TABLE memory_items ADD COLUMN contradiction_key TEXT DEFAULT ''")
            scope_cols=[r[1] for r in self.db.execute('PRAGMA table_info(scope_revisions)').fetchall()]
            for name, decl in (('rules',"TEXT DEFAULT ''"),('rate_limit',"TEXT DEFAULT ''"),
                               ('forbidden_actions',"TEXT DEFAULT ''"),('briefing',"TEXT DEFAULT ''"),
                               ('config',"TEXT DEFAULT '{}'")):
                if name not in scope_cols: self.db.execute(f'ALTER TABLE scope_revisions ADD COLUMN {name} {decl}')
            observation_cols=[r[1] for r in self.db.execute('PRAGMA table_info(observations)').fetchall()]
            for name, decl in (('observed_at','REAL'),('recorded_at','REAL'),('source_revision',"TEXT DEFAULT ''"),
                               ('scope_revision',"TEXT DEFAULT ''"),('authorization_revision',"TEXT DEFAULT ''"),
                               ('revalidate_after','REAL'),('supersedes_id',"TEXT DEFAULT ''"),
                               ('retracts_id',"TEXT DEFAULT ''"),('contradiction_key',"TEXT DEFAULT ''"),
                               ('temporal_state',"TEXT DEFAULT 'active'"),('valid_to','REAL')):
                if name not in observation_cols: self.db.execute(f'ALTER TABLE observations ADD COLUMN {name} {decl}')
            cols=[r[1] for r in self.db.execute('PRAGMA table_info(missions)').fetchall()]
            if 'program_id' not in cols:
                self.db.execute('ALTER TABLE missions ADD COLUMN program_id TEXT')
            grant_cols=[r[1] for r in self.db.execute('PRAGMA table_info(execution_grants)').fetchall()]
            if 'operation_sha256' not in cols and 'operation_sha256' not in grant_cols:
                self.db.execute("ALTER TABLE execution_grants ADD COLUMN operation_sha256 TEXT DEFAULT ''")
            self.db.execute('CREATE INDEX IF NOT EXISTS idx_missions_program ON missions(program_id)')
            program_cols=[r[1] for r in self.db.execute('PRAGMA table_info(programs)').fetchall()]
            if 'archived_at' not in program_cols:
                # v13: a separate, additive lifecycle flag. programs.state is NOT reused for this —
                # it is actively overwritten by update_program_run() on every mission state change
                # (engine.py:32,57,325,342), so storing ARCHIVED there would be silently clobbered
                # back to ACTIVE/WAITING_*/etc. by the very next mission event.
                self.db.execute('ALTER TABLE programs ADD COLUMN archived_at REAL')
            self.db.execute('INSERT INTO memory_fts(memory_id,kind,title,content) SELECT m.memory_id,m.kind,m.title,m.content FROM memory_items m WHERE COALESCE(m.temporal_state,\'\') NOT IN (\'superseded\',\'retracted\') AND NOT EXISTS (SELECT 1 FROM memory_fts f WHERE f.memory_id=m.memory_id)')
            # Backfill legacy mission records into persistent Program workspaces.
            rows=self.db.execute('SELECT id,name,goal,config,program_id,created,updated FROM missions WHERE program_id IS NULL').fetchall()
            for row in rows:
                pid='prog-'+str(row['id'])
                cfg=json.loads(row['config'] or '{}')
                self.db.execute('INSERT OR IGNORE INTO programs(id,name,goal,platform,briefing,config,state,active_run_id,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (pid,row['name'] or 'Program',row['goal'] or '',cfg.get('platform','Generic'),cfg.get('program_details',''),json.dumps(cfg), 'ACTIVE',row['id'],row['created'],row['updated']))
                self.db.execute('UPDATE missions SET program_id=? WHERE id=?',(pid,row['id']))
            self.db.commit()

    def mission(self,**k):
        now=time.time();
        # Every mission has a concrete Program isolation boundary. Legacy/unit-test
        # callers may omit it; derive a stable private program ID rather than leaving
        # a NULL boundary that could later be interpreted as global state.
        program_id=str(k.get('program_id') or ('prog-'+str(k['id'])))
        with self.lock:
            self.db.execute('INSERT OR IGNORE INTO programs(id,name,goal,platform,briefing,config,state,active_run_id,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (program_id,k['name'],k['goal'],'Generic',json.loads(json.dumps(k.get('config',{}))).get('program_details',''),json.dumps(k.get('config',{})), 'ACTIVE',k['id'],now,now))
            self.db.execute('INSERT OR REPLACE INTO missions(id,name,goal,scope,config,state,created,updated,program_id) VALUES(?,?,?,?,?,?,?,?,?)',(k['id'],k['name'],k['goal'],k.get('scope',''),json.dumps(k.get('config',{})),k['state'],now,now,program_id));self.db.commit()
    def create_program(self, *, id, name, goal='', platform='Generic', briefing='', config=None, state='ACTIVE'):
        now=time.time()
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO programs(id,name,goal,platform,briefing,config,state,active_run_id,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',(id,name,goal,platform,briefing,json.dumps(config or {}),state,None,now,now)); self.db.commit()

    def update_program_run(self, pid, run_id=None, state=None):
        with self.lock:
            row=self.db.execute('SELECT state,active_run_id FROM programs WHERE id=?',(pid,)).fetchone()
            if not row:return
            self.db.execute('UPDATE programs SET active_run_id=?,state=?,updated=? WHERE id=?',(run_id if run_id is not None else row['active_run_id'],state or row['state'],time.time(),pid)); self.db.commit()

    def update_program_config(self,pid,cfg):
        with self.lock:
            self.db.execute('UPDATE programs SET config=?,updated=? WHERE id=?',(json.dumps(cfg or {}),time.time(),pid)); self.db.commit()

    def update_program_briefing(self,pid,briefing):
        with self.lock:
            self.db.execute('UPDATE programs SET briefing=?,updated=? WHERE id=?',(str(briefing or ''),time.time(),pid)); self.db.commit()

    def update_mission_config(self,mid,cfg):
        with self.lock:
            self.db.execute('UPDATE missions SET config=?,scope=?,updated=? WHERE id=?',
                            (json.dumps(cfg or {}),str((cfg or {}).get('network_scope','')),time.time(),mid)); self.db.commit()

    def get_program(self,pid): return self.db.execute('SELECT * FROM programs WHERE id=?',(pid,)).fetchone()
    def programs(self,include_archived=False):
        if include_archived:
            return self.db.execute('SELECT * FROM programs ORDER BY updated DESC').fetchall()
        return self.db.execute('SELECT * FROM programs WHERE archived_at IS NULL ORDER BY updated DESC').fetchall()
    def archived_programs(self): return self.db.execute('SELECT * FROM programs WHERE archived_at IS NOT NULL ORDER BY updated DESC').fetchall()
    def program_runs(self,pid): return self.db.execute('SELECT * FROM missions WHERE program_id=? ORDER BY updated DESC',(pid,)).fetchall()

    def _program_has_active_mission(self,pid):
        """Shared guard: True if any mission under this program is not in a terminal state.
        Reuses the exact logic delete_program already applies (store.py, MISSION_STILL_ACTIVE)."""
        runs=self.db.execute('SELECT state FROM missions WHERE program_id=?',(pid,)).fetchall()
        return any(str(r['state']) not in {'COMPLETED','FAILED','CANCELLED'} for r in runs)

    def archive_program(self,pid):
        with self.lock:
            p=self.db.execute('SELECT * FROM programs WHERE id=?',(pid,)).fetchone()
            if not p: return False,'PROGRAM_NOT_FOUND'
            if p['archived_at'] is not None: return False,'ALREADY_ARCHIVED'
            if self._program_has_active_mission(pid): return False,'MISSION_STILL_ACTIVE'
            self.db.execute('UPDATE programs SET archived_at=? WHERE id=?',(time.time(),pid)); self.db.commit()
            return True,None

    def restore_program(self,pid):
        with self.lock:
            p=self.db.execute('SELECT * FROM programs WHERE id=?',(pid,)).fetchone()
            if not p: return False,'PROGRAM_NOT_FOUND'
            if p['archived_at'] is None: return False,'NOT_ARCHIVED'
            self.db.execute('UPDATE programs SET archived_at=NULL,updated=? WHERE id=?',(time.time(),pid)); self.db.commit()
            return True,None

    def update_program_metadata(self,pid,*,name=None,platform=None,program_url=None):
        """Metadata-only patch: name/platform columns plus program_url inside config.
        Deliberately does NOT touch network_scope/code_scope/exclusions/rules/rate_limit/
        forbidden_actions — those stay versioned through save_scope_revision()/the existing
        /revisions endpoint, never overwritten in place."""
        with self.lock:
            p=self.db.execute('SELECT * FROM programs WHERE id=?',(pid,)).fetchone()
            if not p: return False,'PROGRAM_NOT_FOUND'
            new_name=name if name is not None else p['name']
            new_platform=platform if platform is not None else p['platform']
            cfg=json.loads(p['config'] or '{}')
            if program_url is not None: cfg['program_url']=program_url
            self.db.execute('UPDATE programs SET name=?,platform=?,config=?,updated=? WHERE id=?',
                             (new_name,new_platform,json.dumps(cfg),time.time(),pid)); self.db.commit()
            return True,None

    def update_state(self,mid,state):
        with self.lock:self.db.execute('UPDATE missions SET state=?,updated=? WHERE id=?',(state,time.time(),mid));self.db.commit()
    def get_mission(self,mid): return self.db.execute('SELECT * FROM missions WHERE id=?',(mid,)).fetchone()
    def missions(self): return self.db.execute('SELECT * FROM missions ORDER BY updated DESC').fetchall()
    def _put(self,t,mid,obj):
        with self.lock:self.db.execute(f'INSERT OR REPLACE INTO {t}(mission,id,data) VALUES(?,?,?)',(mid,obj.id,json.dumps(obj.__dict__,default=str)));self.db.commit()
    def save_task(self,mid,obj):self._put('tasks',mid,obj)
    def save_evidence(self,mid,obj):self._put('evidence',mid,obj)
    def save_finding(self,mid,obj):self._put('findings',mid,obj)
    def tasks(self,mid):return self.db.execute('SELECT * FROM tasks WHERE mission=? ORDER BY rowid',(mid,)).fetchall()
    def evidence(self,mid):return self.db.execute('SELECT * FROM evidence WHERE mission=? ORDER BY rowid',(mid,)).fetchall()
    def findings(self,mid):return self.db.execute('SELECT * FROM findings WHERE mission=? ORDER BY rowid',(mid,)).fetchall()
    def event(self,mid,typ,data):
        with self.lock:self.db.execute('INSERT INTO events(mission,type,data,ts) VALUES(?,?,?,?)',(mid,typ,json.dumps(data,default=str),time.time()));self.db.commit();return self.db.execute('SELECT last_insert_rowid()').fetchone()[0]
    def events(self,mid,after=0,limit=None):
        if limit is None:
            return self.db.execute('SELECT * FROM events WHERE mission=? AND id>? ORDER BY id',(mid,int(after))).fetchall()
        size=max(1,min(int(limit),5000))
        if int(after)>0:
            return self.db.execute('SELECT * FROM events WHERE mission=? AND id>? ORDER BY id LIMIT ?',(mid,int(after),size)).fetchall()
        rows=self.db.execute('SELECT * FROM events WHERE mission=? ORDER BY id DESC LIMIT ?',(mid,size)).fetchall()
        return list(reversed(rows))

    def event_window(self,mid,after=0,limit=500,before=None):
        limit=max(1,min(int(limit),5000)); after=max(0,int(after or 0))
        row=self.db.execute('SELECT COUNT(*) AS total,MIN(id) AS oldest,MAX(id) AS latest FROM events WHERE mission=?',(mid,)).fetchone()
        if before is not None:
            before=max(0,int(before or 0))
            descending=self.db.execute('SELECT * FROM events WHERE mission=? AND id<? ORDER BY id DESC LIMIT ?',(mid,before,limit)).fetchall()
            rows=list(reversed(descending))
        else:
            rows=self.events(mid,after=after,limit=limit)
        total=int(row['total'] or 0); oldest=int(row['oldest'] or 0); latest=int(row['latest'] or 0)
        if before is not None:
            has_more=bool(rows and int(rows[0]['id'])>oldest)
            truncated=has_more
        else:
            has_more=bool(rows and int(rows[-1]['id'])<latest)
            truncated=bool((after==0 and total>limit) or (after>0 and oldest and after<oldest-1))
        has_older=bool(rows and int(rows[0]['id'])>oldest)
        return {'events':rows,'oldest_seq':oldest,'latest_seq':latest,'event_total':total,
                'next_after':int(rows[-1]['id']) if rows else after,'next_before':int(rows[0]['id']) if rows else before,
                'has_more':has_more,'has_older':has_older,'truncated':truncated}
    def setkv(self,mid,k,v):
        with self.lock:self.db.execute('INSERT OR REPLACE INTO kv VALUES(?,?,?)',(mid,k,json.dumps(v)));self.db.commit()
    def getkv(self,mid,k,default=None):
        r=self.db.execute('SELECT value FROM kv WHERE mission=? AND key=?',(mid,k)).fetchone();return json.loads(r[0]) if r else default
    def memory_upsert(self,mid,item):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        with self.lock:
            existing=self.db.execute('SELECT mission,program_id,embedding,embedding_dim,content_hash,access_count,last_accessed FROM memory_items WHERE memory_id=?',(item['memory_id'],)).fetchone()
            if existing and (existing['program_id'] != pid or (not pid and existing['mission'] != mid)):
                raise ValueError('MEMORY_PROGRAM_MISMATCH')
            content_hash=str(item.get('content_hash') or '')
            # Embeddings describe the exact memory content. A mutable memory record
            # (working state, program snapshot, evolving finding, etc.) must never keep
            # an embedding generated for an older version of that record.
            if existing and existing['content_hash']==content_hash and existing['embedding'] is not None:
                emb=existing['embedding']; emb_dim=int(existing['embedding_dim'] or 0)
            else:
                emb=item.get('embedding')
                emb_dim=int(item.get('embedding_dim',0) or 0)
            # Retrieval telemetry is persistent metadata, not part of the caller's
            # reconstructed memory payload. Preserve it across memory refreshes.
            access_count=int(item.get('access_count', existing['access_count'] if existing else 0) or 0)
            last_accessed=item.get('last_accessed', existing['last_accessed'] if existing else None)
            # Contradiction supersession: a new active memory that shares a
            # contradiction_key with different, still-active content in the same
            # Program (or the same run when there is no Program) retires the older
            # rows, mirroring the observations table. retrieve() already excludes
            # superseded rows; this is the write side that makes that real.
            incoming_state=str(item.get('temporal_state') or '')
            ckey=str(item.get('contradiction_key') or '')
            retired_ids=[]
            if ckey and incoming_state in ('','active','unknown'):
                scope_sql,scope_val=('program_id=?',pid) if pid else ('mission=? AND program_id IS NULL',mid)
                stale=self.db.execute(f"SELECT memory_id FROM memory_items WHERE {scope_sql} AND contradiction_key=? AND memory_id<>? AND COALESCE(content_hash,'')<>? AND COALESCE(temporal_state,'') IN ('','active','unknown')",(scope_val,ckey,item['memory_id'],content_hash)).fetchall()
                retired_ids=[r['memory_id'] for r in stale]
                if retired_ids:
                    now=float(item.get('updated',time.time()))
                    marks=','.join('?'*len(retired_ids))
                    self.db.execute(f"UPDATE memory_items SET temporal_state='superseded',valid_to=? WHERE memory_id IN ({marks})",[now,*retired_ids])
                    self.db.execute(f"DELETE FROM memory_fts WHERE memory_id IN ({marks})",retired_ids)
            self.db.execute('INSERT OR REPLACE INTO memory_items(mission,program_id,memory_id,kind,title,content,source_ids,evidence_ids,confidence,updated,semantic_terms,temporal_state,embedding,embedding_dim,content_hash,layer,valid_from,valid_to,access_count,last_accessed,contradiction_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(mid,pid,item['memory_id'],item['kind'],item['title'],item['content'],json.dumps(item.get('source_ids',[])),json.dumps(item.get('evidence_ids',[])),float(item.get('confidence',1.0)),float(item.get('updated',time.time())),str(item.get('semantic_terms','')),str(item.get('temporal_state','')),emb,emb_dim,content_hash,str(item.get('layer','episodic')),item.get('valid_from'),item.get('valid_to'),access_count,last_accessed,str(item.get('contradiction_key',''))))
            self.db.execute('DELETE FROM memory_fts WHERE memory_id=?',(item['memory_id'],))
            self.db.execute('INSERT INTO memory_fts(memory_id,kind,title,content) VALUES(?,?,?,?)',(item['memory_id'],item['kind'],item['title'],item['content']+' '+str(item.get('semantic_terms',''))))
            self.db.commit()

    def memory_set_embedding(self,memory_id,embedding):
        import array
        vals=array.array('f',[float(x) for x in embedding])
        with self.lock:
            self.db.execute('UPDATE memory_items SET embedding=?,embedding_dim=? WHERE memory_id=?',(vals.tobytes(),len(vals),memory_id)); self.db.commit()

    def memory_embedding_rows(self,mid,program=True,limit=100000):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        if program and pid:
            rows=self.db.execute('SELECT memory_id,embedding,embedding_dim FROM memory_items WHERE program_id=? AND embedding IS NOT NULL ORDER BY updated DESC LIMIT ?',(pid,int(limit))).fetchall()
        else:
            rows=self.db.execute('SELECT memory_id,embedding,embedding_dim FROM memory_items WHERE mission=? AND embedding IS NOT NULL ORDER BY updated DESC LIMIT ?',(mid,int(limit))).fetchall()
        return rows

    def memory_pending_embeddings(self,mid,program=True,limit=32):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        if program and pid:
            rows=self.db.execute('SELECT * FROM memory_items WHERE program_id=? AND embedding IS NULL ORDER BY updated DESC LIMIT ?',(pid,int(limit))).fetchall()
        else:
            rows=self.db.execute('SELECT * FROM memory_items WHERE mission=? AND embedding IS NULL ORDER BY updated DESC LIMIT ?',(mid,int(limit))).fetchall()
        return rows

    def memory_link(self,mid,memory_id,relation,target_type,target_id):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        with self.lock:
            owner=self.db.execute('SELECT mission,program_id FROM memory_items WHERE memory_id=?',(memory_id,)).fetchone()
            if not owner or owner['program_id'] != pid or (not pid and owner['mission'] != mid):
                raise ValueError('MEMORY_PROGRAM_MISMATCH')
            self.db.execute('INSERT OR IGNORE INTO memory_links(mission,program_id,memory_id,relation,target_type,target_id,created) VALUES(?,?,?,?,?,?,?)',(mid,pid,memory_id,relation,target_type,target_id,time.time())); self.db.commit()

    def memory_search_candidates(self,mid,query,program=True,limit=100):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        terms=[x for x in re.findall(r'[a-z0-9_]{2,}',str(query).lower()) if x not in {'the','and','for','with','from','this','that','into','then','current','previous'}]
        if not terms:
            return [(x,None) for x in self.memory_items(mid,program=program)[:limit]]
        match=' OR '.join(f'{t}*' for t in terms[:24])
        try:
            if program and pid:
                rows=self.db.execute('SELECT f.memory_id,bm25(f) AS rank FROM memory_fts f JOIN memory_items m ON m.memory_id=f.memory_id WHERE m.program_id=? AND f MATCH ? ORDER BY rank LIMIT ?',(pid,match,int(limit))).fetchall()
            else:
                rows=self.db.execute('SELECT f.memory_id,bm25(f) AS rank FROM memory_fts f JOIN memory_items m ON m.memory_id=f.memory_id WHERE m.mission=? AND f MATCH ? ORDER BY rank LIMIT ?',(mid,match,int(limit))).fetchall()
            ids=[r['memory_id'] for r in rows]
            by_id={x['memory_id']:x for x in self.memory_items_by_ids(mid,ids,program=program)}
            return [(by_id[r['memory_id']],r['rank']) for r in rows if r['memory_id'] in by_id]
        except sqlite3.OperationalError:
            return [(x,None) for x in self.memory_items(mid,program=program)[:limit]]

    def memory_graph(self,mid,memory_ids=None,limit=200):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        args=[]; q='SELECT memory_id,relation,target_type,target_id,created FROM memory_links WHERE program_id=?'; args.append(pid)
        if memory_ids:
            marks=','.join('?' for _ in memory_ids); q+=f' AND memory_id IN ({marks})'; args.extend(memory_ids)
        q+=' ORDER BY created DESC LIMIT ?'; args.append(int(limit))
        rows=self.db.execute(q,args).fetchall() if pid else self.db.execute('SELECT memory_id,relation,target_type,target_id,created FROM memory_links WHERE mission=? ORDER BY created DESC LIMIT ?',(mid,int(limit))).fetchall()
        return [dict(r) for r in rows]

    def memory_embedding_overview(self):
        total=int(self.db.execute('SELECT COUNT(*) FROM memory_items').fetchone()[0])
        indexed=int(self.db.execute('SELECT COUNT(*) FROM memory_items WHERE embedding IS NOT NULL').fetchone()[0])
        return {'total_items':total,'embedded_items':indexed,'pending_items':max(0,total-indexed)}

    def memory_stats(self,mid):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        if pid:
            total=self.db.execute('SELECT COUNT(*) FROM memory_items WHERE program_id=?',(pid,)).fetchone()[0]
            links=self.db.execute('SELECT COUNT(*) FROM memory_links WHERE program_id=?',(pid,)).fetchone()[0]
            kinds=self.db.execute('SELECT kind,COUNT(*) c FROM memory_items WHERE program_id=? GROUP BY kind ORDER BY c DESC',(pid,)).fetchall()
        else:
            total=self.db.execute('SELECT COUNT(*) FROM memory_items WHERE mission=?',(mid,)).fetchone()[0]
            links=self.db.execute('SELECT COUNT(*) FROM memory_links WHERE mission=?',(mid,)).fetchone()[0]
            kinds=self.db.execute('SELECT kind,COUNT(*) c FROM memory_items WHERE mission=? GROUP BY kind ORDER BY c DESC',(mid,)).fetchall()
        return {'items':int(total),'links':int(links),'kinds':[{ 'kind':r['kind'],'count':int(r['c'])} for r in kinds]}
    def memory_items_by_ids(self,mid,memory_ids,program=False):
        ids=[str(x) for x in (memory_ids or []) if str(x)]
        if not ids:return []
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        marks=','.join('?' for _ in ids)
        if program and pid:
            q=f'SELECT * FROM memory_items WHERE program_id=? AND memory_id IN ({marks}) ORDER BY updated DESC'
            args=[pid,*ids]
        else:
            q=f'SELECT * FROM memory_items WHERE mission=? AND memory_id IN ({marks}) ORDER BY updated DESC'
            args=[mid,*ids]
        rows=self.db.execute(q,args).fetchall()
        out=[]
        for r in rows:
            out.append({'memory_id':r['memory_id'],'kind':r['kind'],'title':r['title'],'content':r['content'],'source_ids':json.loads(r['source_ids'] or '[]'),'evidence_ids':json.loads(r['evidence_ids'] or '[]'),'confidence':r['confidence'],'updated':r['updated'],'semantic_terms':r['semantic_terms'] if 'semantic_terms' in r.keys() else '','temporal_state':r['temporal_state'] if 'temporal_state' in r.keys() else '', 'layer':r['layer'] if 'layer' in r.keys() else 'episodic', 'valid_from':r['valid_from'] if 'valid_from' in r.keys() else None, 'valid_to':r['valid_to'] if 'valid_to' in r.keys() else None, 'access_count':int(r['access_count'] or 0) if 'access_count' in r.keys() else 0, 'contradiction_key':r['contradiction_key'] if 'contradiction_key' in r.keys() else ''})
        return out

    def memory_items(self,mid,program=False):
        m=self.get_mission(mid); pid=m['program_id'] if m else None
        if program and pid:
            rows=self.db.execute('SELECT * FROM memory_items WHERE program_id=? ORDER BY updated DESC',(pid,)).fetchall()
        else:
            rows=self.db.execute('SELECT * FROM memory_items WHERE mission=? ORDER BY updated DESC',(mid,)).fetchall()
        out=[]
        for r in rows:
            out.append({'memory_id':r['memory_id'],'kind':r['kind'],'title':r['title'],'content':r['content'],'source_ids':json.loads(r['source_ids'] or '[]'),'evidence_ids':json.loads(r['evidence_ids'] or '[]'),'confidence':r['confidence'],'updated':r['updated'],'semantic_terms':r['semantic_terms'] if 'semantic_terms' in r.keys() else '','temporal_state':r['temporal_state'] if 'temporal_state' in r.keys() else '', 'layer':r['layer'] if 'layer' in r.keys() else 'episodic', 'valid_from':r['valid_from'] if 'valid_from' in r.keys() else None, 'valid_to':r['valid_to'] if 'valid_to' in r.keys() else None, 'access_count':int(r['access_count'] or 0) if 'access_count' in r.keys() else 0, 'contradiction_key':r['contradiction_key'] if 'contradiction_key' in r.keys() else ''})
        return out
    def memory_touch(self, memory_ids):
        ids=[str(x) for x in (memory_ids or []) if str(x)]
        if not ids:return
        now=time.time()
        with self.lock:
            marks=','.join('?' for _ in ids)
            self.db.execute(f'UPDATE memory_items SET access_count=COALESCE(access_count,0)+1,last_accessed=? WHERE memory_id IN ({marks})',[now,*ids])
            self.db.commit()

    def model_requests(self,mid=None,limit=200):
        """Return correlated model requests with retries and tool calls for audit/diagnostics."""
        q="SELECT id,type,data,ts,mission FROM events WHERE type IN ('model.start','model.finish','model.error','model.rate_limited','model.retry','model.cancelled','tool.start','tool.finish','tool.error','integration.tool.start','integration.tool.finish','integration.tool.error')"
        args=[]
        if mid:
            q += ' AND mission=?'; args.append(mid)
        q += ' ORDER BY id DESC LIMIT ?'; args.append(int(limit)*20)
        rows=self.db.execute(q,args).fetchall()
        reqs={}; order=[]; uncorrelated=[]
        for r in reversed(rows):
            d=json.loads(r['data'] or '{}'); typ=r['type']; rid=d.get('request_id') or d.get('model_request_id')
            if typ.startswith('model.') and not rid:
                continue
            if not rid:
                continue
            if rid not in reqs:
                reqs[rid]={'request_id':rid,'mission_id':r['mission'],'role':d.get('role'),'provider':d.get('provider'),'model':d.get('model'),'served_model':d.get('served_model'),'cycle':d.get('cycle'),'operation':d.get('operation'),'context_id':d.get('context_id'),'started_at':r['ts'],'finished_at':None,'status':'RUNNING','attempts':0,'retries':0,'rate_limits':0,'errors':0,'latency_ms':None,'message_count':d.get('message_count'),'context_chars':d.get('context_chars'),'usage':{},'tools':[],'session_affinity':None,'routing_mode':None,'routing_trace':[],'provider_request_id':None,'response_id':None}
                order.append(rid)
            x=reqs[rid]
            if typ=='model.start':
                x.update({'started_at':r['ts'],'role':d.get('role',x.get('role')),'provider':d.get('provider',x.get('provider')),'model':d.get('model',x.get('model')),'cycle':d.get('cycle',x.get('cycle')),'operation':d.get('operation',x.get('operation')),'context_id':d.get('context_id',x.get('context_id')),'message_count':d.get('message_count',x.get('message_count')),'context_chars':d.get('context_chars',x.get('context_chars'))})
            elif typ=='model.finish':
                x.update({'finished_at':r['ts'],'status':'SUCCESS','served_model':d.get('served_model') or d.get('model'),'latency_ms':d.get('latency_ms'),'usage':d.get('usage') or {},'finish_reason':d.get('finish_reason'),'response_present':d.get('response_present'),'response_chars':d.get('chars'),'session_affinity':d.get('session_affinity'),'routing_mode':d.get('routing_mode'),'routing_trace':d.get('routing_trace') or [],'provider_request_id':d.get('provider_request_id'),'response_id':d.get('response_id')})
            elif typ=='model.error':
                x.update({'finished_at':r['ts'],'status':'ERROR','errors':x['errors']+1,'error':d.get('error'),'status_code':d.get('status')})
            elif typ=='model.rate_limited':
                x['rate_limits']+=1; x['retries']+=1; x['attempts']=max(x['attempts'],int(d.get('attempt',0) or 0)); x['last_retry_after']=d.get('retry_after')
            elif typ=='model.retry':
                x['retries']+=1; x['attempts']=max(x['attempts'],int(d.get('attempt',0) or 0)); x['last_retry_after']=d.get('retry_after'); x['last_retry_error']=d.get('error') or d.get('status')
            elif typ=='model.cancelled':
                x.update({'finished_at':r['ts'],'status':'CANCELLED'})
            elif typ.startswith('tool.') or typ.startswith('integration.tool.'):
                if typ.endswith('.start'):
                    x['tools'].append({'tool':d.get('tool'),'status':'RUNNING','started_at':r['ts'],'args':d.get('args'),'integration':d.get('integration'),'terminal_command':d.get('terminal_command')})
                else:
                    candidates=[z for z in reversed(x['tools']) if z.get('tool')==d.get('tool') and z.get('status')=='RUNNING']
                    z=candidates[0] if candidates else None
                    if z:
                        z['status']='SUCCESS' if typ.endswith('.finish') and d.get('ok',True) else 'ERROR'; z['finished_at']=r['ts']; z['latency_ms']=d.get('latency_ms'); z['summary']=d.get('summary'); z['error']=d.get('error')
        out=[]
        for rid in reversed(order):
            x=reqs[rid]; u=x.get('usage') or {}; x['input_tokens']=int(u.get('prompt_tokens') or u.get('input_tokens') or 0); x['output_tokens']=int(u.get('completion_tokens') or u.get('output_tokens') or 0); x['total_tokens']=int(u.get('total_tokens') or (x['input_tokens']+x['output_tokens'])); x['tool_count']=len(x['tools']); out.append(x)
        return out[:int(limit)]


    def delete_program(self,pid):
        """Permanently remove one Program and its program-scoped operational records.
        Global promoted knowledge is intentionally preserved. Active missions are rejected.
        """
        with self.lock:
            p=self.db.execute('SELECT * FROM programs WHERE id=?',(pid,)).fetchone()
            if not p: return False,'PROGRAM_NOT_FOUND'
            runs=self.db.execute('SELECT id,state FROM missions WHERE program_id=?',(pid,)).fetchall()
            active=[r for r in runs if str(r['state']) not in {'COMPLETED','FAILED','CANCELLED'}]
            if active: return False,'MISSION_STILL_ACTIVE'
            mids=[r['id'] for r in runs]
            if mids:
                q=','.join('?' for _ in mids)
                # Operational tables keyed by mission.
                for table,col in [('tasks','mission'),('evidence','mission'),('findings','mission'),('events','mission'),('kv','mission'),('memory_items','mission'),('memory_links','mission'),('context_bundles','mission_id'),('work_packages','mission_id'),('stop_journal','mission_id'),('authorization_records','mission_id'),('execution_grants','mission_id'),('execution_attempts','mission_id'),('investigations','mission_id'),('coverage_items','mission_id'),('observations','mission_id'),('assertions','mission_id'),('verification_records','mission_id'),('decision_records','mission_id')]:
                    self.db.execute(f'DELETE FROM {table} WHERE {col} IN ({q})',mids)
                self.db.execute(f'DELETE FROM memory_fts WHERE memory_id NOT IN (SELECT memory_id FROM memory_items)')
                self.db.execute(f'DELETE FROM missions WHERE id IN ({q})',mids)
            self.db.execute('DELETE FROM scope_revisions WHERE program_id=?',(pid,))
            self.db.execute('DELETE FROM stop_journal WHERE program_id=?',(pid,))
            self.db.execute('DELETE FROM programs WHERE id=?',(pid,))
            self.db.commit()
            return True,None

    def model_usage(self,mid=None):
        q="SELECT type,data,ts,mission FROM events WHERE type IN ('model.finish','model.error','model.rate_limited','model.retry')"
        args=()
        if mid:
            q += ' AND mission=?'; args=(mid,)
        rows=self.db.execute(q,args).fetchall()
        daily={} ; cycles={} ; models={} ; operations={} ; totals={'requests':0,'successful':0,'errors':0,'rate_limited':0,'retries':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'latency_ms':0,'context_chars':0} ; router_daily={} ; router_cycles={} ; router_totals={'requests':0,'successful':0,'errors':0,'rate_limited':0,'retries':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'latency_ms':0}
        for r in rows:
            d=json.loads(r['data'] or '{}'); typ=r['type']; ts=float(r['ts']); day=time.strftime('%Y-%m-%d',time.localtime(ts)); cycle=str(d.get('cycle') or d.get('usage',{}).get('cycle') or 'unknown')
            if typ=='model.finish':
                u=d.get('usage') or {}; inp=int(u.get('prompt_tokens') or u.get('input_tokens') or 0); out=int(u.get('completion_tokens') or u.get('output_tokens') or 0); total=int(u.get('total_tokens') or (inp+out)); role=d.get('role','unknown'); provider=d.get('provider','unknown'); served=d.get('served_model') or d.get('model') or 'unknown'
                totals['requests']+=1; totals['successful']+=1; totals['input_tokens']+=inp; totals['output_tokens']+=out; totals['total_tokens']+=total; totals['latency_ms']+=int(d.get('latency_ms') or 0); totals['context_chars']+=int(d.get('context_chars') or 0)
                is_router=(provider=='router' or role=='master')
                if is_router:
                    router_totals['requests']+=1; router_totals['successful']+=1; router_totals['input_tokens']+=inp; router_totals['output_tokens']+=out; router_totals['total_tokens']+=total; router_totals['latency_ms']+=int(d.get('latency_ms') or 0)
                    rr=router_daily.setdefault(day,{'date':day,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0})
                    rr['requests']+=1; rr['input_tokens']+=inp; rr['output_tokens']+=out; rr['total_tokens']+=total
                    rc=router_cycles.setdefault(cycle,{'cycle':cycle,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0})
                    rc['requests']+=1; rc['input_tokens']+=inp; rc['output_tokens']+=out; rc['total_tokens']+=total
                mk=models.setdefault(served,{'model':served,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0}); mk['requests']+=1; mk['input_tokens']+=inp; mk['output_tokens']+=out; mk['total_tokens']+=total; op=str(d.get('operation') or 'inference'); ok=operations.setdefault(op,{'operation':op,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'avg_context_chars':0,'_context_sum':0,'avg_latency_ms':0,'_latency_sum':0}); ok['requests']+=1; ok['input_tokens']+=inp; ok['output_tokens']+=out; ok['total_tokens']+=total; ok['_context_sum']+=int(d.get('context_chars') or 0); ok['_latency_sum']+=int(d.get('latency_ms') or 0)
                row=daily.setdefault(day,{'date':day,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'errors':0,'rate_limited':0})
                row['requests']+=1; row['input_tokens']+=inp; row['output_tokens']+=out; row['total_tokens']+=total
                ck=cycles.setdefault(cycle,{'cycle':cycle,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'errors':0,'rate_limited':0})
                ck['requests']+=1; ck['input_tokens']+=inp; ck['output_tokens']+=out; ck['total_tokens']+=total
            elif typ=='model.error':
                totals['errors']+=1; daily.setdefault(day,{'date':day,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'errors':0,'rate_limited':0})['errors']+=1
                if d.get('provider')=='router' or d.get('role')=='master': router_totals['errors']+=1
            elif typ=='model.rate_limited':
                totals['rate_limited']+=1; daily.setdefault(day,{'date':day,'requests':0,'input_tokens':0,'output_tokens':0,'total_tokens':0,'errors':0,'rate_limited':0})['rate_limited']+=1
                if d.get('provider')=='router' or d.get('role')=='master': router_totals['rate_limited']+=1
            elif typ=='model.retry':
                totals['retries']+=1
                if d.get('provider')=='router' or d.get('role')=='master': router_totals['retries']+=1
        days=sorted(daily.values(),key=lambda x:x['date'])
        cyc=[]
        for k,v in sorted(cycles.items(),key=lambda kv:(kv[0]=='unknown', int(kv[0]) if kv[0].isdigit() else 0)): cyc.append(v)
        totals['avg_latency_ms']=round(totals['latency_ms']/totals['successful'],1) if totals['successful'] else 0; totals['avg_context_chars']=round(totals['context_chars']/totals['successful']) if totals['successful'] else 0; router_totals['avg_latency_ms']=round(router_totals['latency_ms']/router_totals['successful'],1) if router_totals['successful'] else 0; router_totals['avg_tokens_per_request']=round(router_totals['total_tokens']/router_totals['successful'],1) if router_totals['successful'] else 0; for_op=[]; [v.update(avg_context_chars=round(v.pop('_context_sum')/v['requests']) if v['requests'] else 0, avg_latency_ms=round(v.pop('_latency_sum')/v['requests'],1) if v['requests'] else 0) or for_op.append(v) for v in operations.values()]; return {'scope':'mission' if mid else 'all','mission_id':mid or None,'totals':totals,'daily':days,'cycles':cyc,'models':sorted(models.values(),key=lambda x:-x['total_tokens']),'operations':sorted(for_op,key=lambda x:-x['total_tokens']),'router':{'totals':router_totals,'daily':sorted(router_daily.values(),key=lambda x:x['date']),'cycles':[v for k,v in sorted(router_cycles.items(),key=lambda kv:(kv[0]=='unknown', int(kv[0]) if kv[0].isdigit() else 0))]}}


    def save_scope_revision(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO scope_revisions(id,program_id,version,network_scope,code_scope,exclusions,basis,status,created,rules,rate_limit,forbidden_actions,briefing,config) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (obj.id,obj.program_id,obj.version,obj.network_scope,obj.code_scope,obj.exclusions,obj.basis,obj.status,obj.created_at,
                 getattr(obj,'rules',''),getattr(obj,'rate_limit',''),getattr(obj,'forbidden_actions',''),getattr(obj,'briefing',''),
                 json.dumps(getattr(obj,'config',{}) or {},sort_keys=True,default=str)));self.db.commit()
    def scope_revisions(self,program_id):
        return self.db.execute('SELECT * FROM scope_revisions WHERE program_id=? ORDER BY version',(program_id,)).fetchall()
    def latest_scope_revision(self,program_id):
        return self.db.execute('SELECT * FROM scope_revisions WHERE program_id=? ORDER BY version DESC LIMIT 1',(program_id,)).fetchone()

    def request_stop(self,mission_id,reason='operator_stop'):
        with self.lock:
            mission=self.get_mission(mission_id)
            if not mission: raise ValueError('MISSION_NOT_FOUND')
            epoch=int(self.getkv(mission_id,'stop_epoch',0) or 0)+1
            now=time.time(); self.setkv(mission_id,'stop_epoch',epoch); self.setkv(mission_id,'stop_requested',True); self.setkv(mission_id,'stop_status','stopping')
            self.db.execute("UPDATE execution_grants SET status='revoked' WHERE mission_id=? AND status='issued'",(mission_id,))
            self.db.execute('INSERT INTO stop_journal(program_id,mission_id,epoch,action,status,reason,created) VALUES(?,?,?,?,?,?,?)',
                            (mission['program_id'],mission_id,epoch,'STOP','requested',str(reason),now))
            self.db.commit()
            return {'stop_epoch':epoch,'stop_status':'stopping','stop_requested':True,'created':now}

    def acknowledge_stop(self,mission_id,status):
        status=str(status)
        if status not in {'stopped','outcome_unknown'}: raise ValueError('INVALID_STOP_STATUS')
        with self.lock:
            self.setkv(mission_id,'stop_status',status)
            row=self.db.execute('SELECT id FROM stop_journal WHERE mission_id=? ORDER BY id DESC LIMIT 1',(mission_id,)).fetchone()
            if row: self.db.execute('UPDATE stop_journal SET status=?,acknowledged=? WHERE id=?',(status,time.time(),row['id']))
            self.db.commit()
            return {'stop_status':status,'stop_epoch':int(self.getkv(mission_id,'stop_epoch',0) or 0)}

    def clear_stop_for_continue(self,mission_id):
        with self.lock:
            mission=self.get_mission(mission_id)
            if not mission: raise ValueError('MISSION_NOT_FOUND')
            if self.db.execute("SELECT 1 FROM execution_attempts WHERE mission_id=? AND status IN ('unknown','started') LIMIT 1",(mission_id,)).fetchone():
                raise ValueError('EXECUTION_OUTCOME_UNKNOWN')
            epoch=int(self.getkv(mission_id,'stop_epoch',0) or 0)+1
            now=time.time(); self.setkv(mission_id,'stop_epoch',epoch); self.setkv(mission_id,'stop_requested',False); self.setkv(mission_id,'stop_status','none')
            self.db.execute('INSERT INTO stop_journal(program_id,mission_id,epoch,action,status,reason,created,acknowledged) VALUES(?,?,?,?,?,?,?,?)',
                            (mission['program_id'],mission_id,epoch,'CONTINUE','operator_requested','explicit_operator_continue',now,now))
            self.db.commit()
            return epoch

    def save_work_package(self,mission_id,package_id,cycle,state,objective,contract,contract_sha256,scope_revision_id='',authorization_revision='',result=None):
        mission=self.get_mission(mission_id)
        if not mission: raise ValueError('MISSION_NOT_FOUND')
        program_id=mission['program_id']; now=time.time()
        encoded=json.dumps(contract or {},ensure_ascii=False,sort_keys=True,default=str)
        with self.lock:
            old=self.db.execute('SELECT * FROM work_packages WHERE mission_id=? AND package_id=?',(mission_id,package_id)).fetchone()
            created=old['created'] if old else now; admitted=old['admitted_at'] if old else None
            started=old['started_at'] if old else None; completed=old['completed_at'] if old else None
            if state in {'admitted','executing'} and admitted is None: admitted=now
            if state=='executing' and started is None: started=now
            if state in {'completed','partial','blocked','failed','unknown'}: completed=now
            self.db.execute('INSERT OR REPLACE INTO work_packages(mission_id,program_id,package_id,cycle,state,objective,contract,contract_sha256,scope_revision_id,authorization_revision,created,admitted_at,started_at,completed_at,result) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (mission_id,program_id,package_id,int(cycle),state,str(objective or ''),encoded,contract_sha256,scope_revision_id,authorization_revision,created,admitted,started,completed,
                 json.dumps(result or {},ensure_ascii=False,sort_keys=True,default=str)))
            self.db.commit()
            return self._work_package_row(self.db.execute('SELECT * FROM work_packages WHERE mission_id=? AND package_id=?',(mission_id,package_id)).fetchone())

    @staticmethod
    def _work_package_row(row):
        d=dict(row); d['contract']=json.loads(d.get('contract') or '{}'); d['result']=json.loads(d.get('result') or '{}'); return d

    def work_packages(self,mission_id,limit=100):
        rows=self.db.execute('SELECT * FROM work_packages WHERE mission_id=? ORDER BY cycle DESC LIMIT ?',(mission_id,max(1,min(int(limit),500)))).fetchall()
        return [self._work_package_row(r) for r in reversed(rows)]

    def save_context_bundle(self,mission_id,role,manifest,messages):
        mission=self.get_mission(mission_id)
        if not mission: raise ValueError('MISSION_NOT_FOUND')
        if manifest.get('program_id') != mission['program_id'] or manifest.get('mission_id') != mission_id:
            raise ValueError('CONTEXT_SCOPE_MISMATCH')
        for ref in manifest.get('source_refs') or []:
            if not isinstance(ref,dict):raise ValueError('CONTEXT_SOURCE_INVALID')
            kind=str(ref.get('type') or ''); source_id=str(ref.get('id') or '')
            if not source_id:continue
            valid=False
            if kind=='mission':valid=(source_id==mission_id)
            elif kind=='program':valid=(source_id==str(mission['program_id'] or ''))
            elif kind=='memory_projection':
                owner=self.db.execute('SELECT program_id FROM memory_items WHERE memory_id=?',(source_id,)).fetchone()
                valid=bool(owner and str(owner['program_id'] or '')==str(mission['program_id'] or ''))
            elif kind=='scope_revision':
                owner=self.db.execute('SELECT program_id FROM scope_revisions WHERE id=?',(source_id,)).fetchone()
                valid=bool(owner and str(owner['program_id'])==str(mission['program_id'] or ''))
            elif kind in {'evidence','task','observation','work_package'}:
                table={'evidence':'evidence','task':'tasks','observation':'observations','work_package':'work_packages'}[kind]
                mission_col='mission' if kind in {'evidence','task'} else 'mission_id'
                owner=self.db.execute(f'SELECT 1 FROM {table} WHERE {mission_col}=? AND '+('id' if kind in {'evidence','task','observation'} else 'package_id')+'=? LIMIT 1',(mission_id,source_id)).fetchone()
                valid=bool(owner)
                # A freshly admitted Work Package may reference its in-memory task
                # contract before the legacy tasks table is materialized. The package
                # itself is authoritative for that bounded contract and is still
                # program/mission scoped, so this does not weaken cross-program checks.
                if kind=='task' and not valid:
                    packages=self.db.execute('SELECT contract FROM work_packages WHERE mission_id=? ORDER BY cycle DESC LIMIT 20',(mission_id,)).fetchall()
                    for package_row in packages:
                        try:
                            contract=json.loads(package_row['contract'] or '[]')
                        except Exception:
                            contract=[]
                        if any(isinstance(item,dict) and str(item.get('id'))==source_id for item in (contract if isinstance(contract,list) else [])):
                            valid=True; break
            elif kind=='authorization':
                owner=self.db.execute('SELECT program_id FROM authorization_records WHERE id=?',(source_id,)).fetchone()
                valid=bool(owner and str(owner['program_id'] or '')==str(mission['program_id'] or ''))
            if not valid:raise ValueError('CONTEXT_SOURCE_SCOPE_MISMATCH:'+kind)
        with self.lock:
            previous=self.db.execute('SELECT COALESCE(MAX(generation),0) FROM context_bundles WHERE mission_id=? AND role=?',(mission_id,role)).fetchone()[0]
            stored=dict(manifest); stored['generation']=int(previous)+1
            self.db.execute('INSERT INTO context_bundles(context_id,program_id,mission_id,role,generation,manifest,messages,status,created) VALUES(?,?,?,?,?,?,?,?,?)',
                (stored['context_id'],mission['program_id'],mission_id,role,stored['generation'],json.dumps(stored,ensure_ascii=False,sort_keys=True,default=str),
                 json.dumps(messages,ensure_ascii=False,sort_keys=True,default=str),'prepared',float(stored['created_at'])))
            self.db.commit()
            return stored

    def context_bundles(self,mission_id,limit=30):
        rows=self.db.execute('SELECT manifest FROM context_bundles WHERE mission_id=? ORDER BY generation DESC LIMIT ?',(mission_id,max(1,min(int(limit),200)))).fetchall()
        return [json.loads(r['manifest']) for r in reversed(rows)]

    def context_bundle(self,mission_id,context_id):
        row=self.db.execute('SELECT manifest,messages FROM context_bundles WHERE mission_id=? AND context_id=?',(mission_id,context_id)).fetchone()
        return {'manifest':json.loads(row['manifest']),'messages':json.loads(row['messages'])} if row else None

    def save_authorization_record(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO authorization_records(id,program_id,mission_id,proposal_id,action,target,status,reason,basis,created,resolved) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.proposal_id,obj.action,obj.target,obj.status,obj.reason,obj.basis,obj.created_at,obj.resolved_at));self.db.commit()
    def authorization_records(self,mission_id):
        return self.db.execute('SELECT * FROM authorization_records WHERE mission_id=? ORDER BY created',(mission_id,)).fetchall()
    def update_authorization_record(self,obj):
        with self.lock:
            self.db.execute('UPDATE authorization_records SET status=?,reason=?,resolved=? WHERE id=?',(obj.status,obj.reason,obj.resolved_at,obj.id));self.db.commit()

    def save_execution_grant(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO execution_grants(id,authorization_id,program_id,mission_id,action,target,scope_snapshot,status,issued,expires,operation_sha256) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(obj.id,obj.authorization_id,obj.program_id,obj.mission_id,obj.action,obj.target,json.dumps(obj.scope_snapshot,sort_keys=True,default=str),obj.status,obj.issued_at,obj.expires_at,obj.operation_sha256));self.db.commit()
    def execution_grants(self,mission_id):
        return self.db.execute('SELECT * FROM execution_grants WHERE mission_id=? ORDER BY issued',(mission_id,)).fetchall()
    def consume_execution_grant(self,grant_id):
        with self.lock:self.db.execute("UPDATE execution_grants SET status='consumed' WHERE id=? AND status='issued'",(grant_id,));self.db.commit()

    def save_execution_attempt(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO execution_attempts(id,program_id,mission_id,task_id,grant_id,operation,target,status,result_sha256,error,started,finished) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.task_id,obj.grant_id,obj.operation,obj.target,obj.status,obj.result_sha256,obj.error,obj.started_at,obj.finished_at));self.db.commit()
    def claim_execution_grant(self,obj,scope_snapshot,operation_sha256):
        """Consume one concrete grant and journal its attempt in one transaction."""
        with self.lock:
            grant=self.db.execute('SELECT * FROM execution_grants WHERE id=?',(obj.grant_id,)).fetchone()
            if not grant or grant['status']!='issued':raise ValueError('GRANT_NOT_ISSUED')
            if grant['expires'] is None or grant['expires']<=time.time():raise ValueError('GRANT_EXPIRED')
            if grant['program_id']!=obj.program_id or grant['mission_id']!=obj.mission_id or grant['target']!=obj.target:
                raise ValueError('GRANT_CONTEXT_MISMATCH')
            if not grant['operation_sha256'] or grant['operation_sha256']!=operation_sha256:
                raise ValueError('GRANT_OPERATION_MISMATCH')
            if json.loads(grant['scope_snapshot'])!=scope_snapshot:raise ValueError('GRANT_SCOPE_CHANGED')
            auth=self.db.execute('SELECT * FROM authorization_records WHERE id=?',(grant['authorization_id'],)).fetchone()
            if not auth or auth['status']!='authorized' or auth['program_id']!=obj.program_id or auth['mission_id']!=obj.mission_id:
                raise ValueError('AUTHORIZATION_REVOKED')
            if self.getkv(obj.mission_id,'stop_requested',False):raise ValueError('MANUAL_STOP')
            if obj.task_id and not self.db.execute('SELECT 1 FROM tasks WHERE mission=? AND id=?',(obj.mission_id,obj.task_id)).fetchone():
                # Direct orchestrator callers may execute a task from a freshly
                # admitted Work Package before the legacy tasks table is materialized.
                # Validate it against the mission-scoped package contract instead.
                valid_contract=False
                packages=self.db.execute('SELECT contract FROM work_packages WHERE mission_id=? ORDER BY cycle DESC LIMIT 20',(obj.mission_id,)).fetchall()
                for package_row in packages:
                    try: contract=json.loads(package_row['contract'] or '[]')
                    except Exception: contract=[]
                    if any(isinstance(item,dict) and str(item.get('id'))==str(obj.task_id) for item in (contract if isinstance(contract,list) else [])):
                        valid_contract=True; break
                if not valid_contract: raise ValueError('TASK_MISSION_MISMATCH')
            with self.db:
                self.db.execute("UPDATE execution_grants SET status='consumed' WHERE id=? AND status='issued'",(obj.grant_id,))
                self.db.execute('INSERT INTO execution_attempts(id,program_id,mission_id,task_id,grant_id,operation,target,status,result_sha256,error,started,finished) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.task_id,obj.grant_id,obj.operation,obj.target,obj.status,obj.result_sha256,obj.error,obj.started_at,obj.finished_at))
    def update_execution_attempt(self,obj):
        with self.lock:
            self.db.execute('UPDATE execution_attempts SET status=?,result_sha256=?,error=?,finished=? WHERE id=?',(obj.status,obj.result_sha256,obj.error,obj.finished_at,obj.id));self.db.commit()
    def execution_attempts(self,mission_id):
        return self.db.execute('SELECT * FROM execution_attempts WHERE mission_id=? ORDER BY started',(mission_id,)).fetchall()

    def save_investigation(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO investigations(id,program_id,mission_id,question,status,created,updated) VALUES(?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.question,obj.status,obj.created_at,obj.updated_at));self.db.commit()
    def investigations(self,mission_id): return self.db.execute('SELECT * FROM investigations WHERE mission_id=? ORDER BY updated DESC',(mission_id,)).fetchall()

    def save_coverage_item(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO coverage_items(id,program_id,mission_id,investigation_id,task_id,title,status,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.investigation_id,obj.task_id,obj.title,obj.status,obj.created_at,obj.updated_at));self.db.commit()
    def coverage_items(self,mission_id): return self.db.execute('SELECT * FROM coverage_items WHERE mission_id=? ORDER BY updated DESC',(mission_id,)).fetchall()

    def save_observation(self,obj):
        mission=self.get_mission(obj.mission_id)
        if not mission:raise ValueError('MISSION_NOT_FOUND')
        if str(mission['program_id'] or '')!=str(obj.program_id or ''):
            raise ValueError('OBSERVATION_PROGRAM_MISMATCH')
        now=time.time(); observed=float(obj.observed_at or obj.created_at or now)
        recorded=float(obj.recorded_at or now)
        config=json.loads(mission['config'] or '{}')
        scope_revision=str(obj.scope_revision or config.get('scope_revision_id') or '')
        authorization_revision=str(obj.authorization_revision or hashlib.sha256(json.dumps({k:config.get(k,'') for k in ('network_scope','code_scope','exclusions','rules','rate_limit','forbidden_actions')},sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest())
        temporal_state=str(obj.temporal_state or 'active')
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                if obj.supersedes_id:
                    prior=self.db.execute('SELECT program_id FROM observations WHERE id=?',(obj.supersedes_id,)).fetchone()
                    if not prior or str(prior['program_id'] or '')!=str(obj.program_id or ''):raise ValueError('OBSERVATION_SUPERSESSION_SCOPE_MISMATCH')
                    self.db.execute("UPDATE observations SET temporal_state='superseded',valid_to=? WHERE id=?",(observed,obj.supersedes_id))
                if obj.retracts_id:
                    prior=self.db.execute('SELECT program_id FROM observations WHERE id=?',(obj.retracts_id,)).fetchone()
                    if not prior or str(prior['program_id'] or '')!=str(obj.program_id or ''):raise ValueError('OBSERVATION_RETRACTION_SCOPE_MISMATCH')
                    self.db.execute("UPDATE observations SET temporal_state='retracted',valid_to=? WHERE id=?",(observed,obj.retracts_id))
                if obj.contradiction_key and not obj.supersedes_id and not obj.retracts_id:
                    prior=self.db.execute("SELECT id,statement FROM observations WHERE program_id=? AND contradiction_key=? AND temporal_state IN ('active','unknown') AND id<>?",(obj.program_id,obj.contradiction_key,obj.id)).fetchall()
                    conflict=[r for r in prior if str(r['statement'] or '')!=str(obj.statement or '')]
                    if conflict:
                        self.db.execute("UPDATE observations SET temporal_state='contradicted' WHERE program_id=? AND contradiction_key=? AND temporal_state IN ('active','unknown')",(obj.program_id,obj.contradiction_key))
                        temporal_state='contradicted'
                # Every source reference is checked against the owning Program when
                # it resolves to a durable evidence or execution record.
                for source_id in (obj.source_ids or []):
                    evidence_row=self.db.execute('SELECT mission FROM evidence WHERE id=?',(str(source_id),)).fetchone()
                    if evidence_row:
                        source_mission=self.db.execute('SELECT program_id FROM missions WHERE id=?',(evidence_row['mission'],)).fetchone()
                        if source_mission and str(source_mission['program_id'] or '')!=str(obj.program_id or ''):raise ValueError('OBSERVATION_SOURCE_PROGRAM_MISMATCH')
                    attempt_row=self.db.execute('SELECT program_id FROM execution_attempts WHERE id=?',(str(source_id),)).fetchone()
                    if attempt_row and str(attempt_row['program_id'] or '')!=str(obj.program_id or ''):raise ValueError('OBSERVATION_SOURCE_PROGRAM_MISMATCH')
                self.db.execute('INSERT OR REPLACE INTO observations(id,program_id,mission_id,statement,source_ids,created,observed_at,recorded_at,source_revision,scope_revision,authorization_revision,revalidate_after,supersedes_id,retracts_id,contradiction_key,temporal_state,valid_to) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (obj.id,obj.program_id,obj.mission_id,obj.statement,json.dumps(obj.source_ids),obj.created_at,observed,recorded,str(obj.source_revision or ''),scope_revision,authorization_revision,obj.revalidate_after,str(obj.supersedes_id or ''),str(obj.retracts_id or ''),str(obj.contradiction_key or ''),temporal_state,obj.valid_to))
                self.db.commit()
            except Exception:
                self.db.rollback();raise
    def observations(self,mission_id): return self.db.execute('SELECT * FROM observations WHERE mission_id=? ORDER BY created DESC',(mission_id,)).fetchall()

    def stop_history(self,mission_id,limit=100):
        rows=self.db.execute('SELECT * FROM stop_journal WHERE mission_id=? ORDER BY id DESC LIMIT ?',(mission_id,max(1,min(int(limit),500)))).fetchall()
        return [dict(row) for row in reversed(rows)]

    def save_assertion(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO assertions(id,program_id,mission_id,proposition,status,supporting_ids,contradicting_ids,assumptions,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.proposition,obj.status,json.dumps(obj.supporting_observation_ids),json.dumps(obj.contradicting_observation_ids),json.dumps(obj.assumptions),obj.created_at,obj.updated_at));self.db.commit()
    def assertions(self,mission_id): return self.db.execute('SELECT * FROM assertions WHERE mission_id=? ORDER BY updated DESC',(mission_id,)).fetchall()

    def save_verification_record(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO verification_records(id,program_id,mission_id,assertion_id,profile,status,reason,evidence_ids,created) VALUES(?,?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.assertion_id,json.dumps(obj.profile,sort_keys=True,default=str),obj.status,obj.reason,json.dumps(obj.evidence_ids),obj.created_at));self.db.commit()
    def verification_records(self,mission_id): return self.db.execute('SELECT * FROM verification_records WHERE mission_id=? ORDER BY created DESC',(mission_id,)).fetchall()

    def save_decision_record(self,obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO decision_records(id,program_id,mission_id,decision,rationale,inputs,alternatives,created) VALUES(?,?,?,?,?,?,?,?)',(obj.id,obj.program_id,obj.mission_id,obj.decision,obj.rationale,json.dumps(obj.inputs,sort_keys=True,default=str),json.dumps(obj.alternatives),obj.created_at));self.db.commit()
    def decision_records(self,mission_id): return self.db.execute('SELECT * FROM decision_records WHERE mission_id=? ORDER BY created DESC',(mission_id,)).fetchall()

    def status(self):
        with self.lock:
            journal=self.db.execute('PRAGMA journal_mode').fetchone()[0]
            integrity=self.db.execute('PRAGMA integrity_check').fetchone()[0]
            counts={}
            for table in ('missions','tasks','evidence','findings','events','kv'):
                counts[table]=self.db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            return {'path':self.path if hasattr(self,'path') else '', 'journal_mode':journal, 'synchronous':'NORMAL', 'integrity_check':integrity, 'counts':counts}

    def recover_interrupted(self):
        with self.lock:
            self.db.execute("UPDATE execution_attempts SET status='unknown',error='PROCESS_INTERRUPTED_OUTCOME_UNKNOWN',finished=? WHERE status='started'",(time.time(),))
            self.db.execute("UPDATE execution_grants SET status='revoked' WHERE status='issued'")
            self.db.execute("UPDATE missions SET state='RECOVERY',updated=? WHERE state IN ('PREFLIGHT','SCOPE_VALIDATION','PLANNING','EXECUTING','OBSERVING','POLICY_CHECK','TASK_READY','TASK_GENERATION','REPLANNING','VERIFYING','EVIDENCE_PROCESSING','FINDING_ANALYSIS','REPORT_READY')",(time.time(),))
            for mission in self.missions():
                mid=mission['id']
                unknown=self.db.execute("SELECT 1 FROM execution_attempts WHERE mission_id=? AND status='unknown'",(mid,)).fetchone()
                if self.getkv(mid,'stop_requested',False) or unknown:
                    self.update_state(mid,'WAITING_FOR_OPERATOR')
                    self.setkv(mid,'wait_reason','MANUAL_STOP' if self.getkv(mid,'stop_requested',False) else 'EXECUTION_OUTCOME_UNKNOWN')
                    if self.getkv(mid,'stop_requested',False):self.setkv(mid,'stop_status','unknown' if unknown else 'stopped')
            self.db.commit()

    # Reviewed global knowledge promotion. Candidate lineage and review records
    # are stored separately from the public catalog and are never joined into
    # active_knowledge_publications().
    def save_candidate(self,candidate):
        lineage=candidate.lineage
        if not str(lineage.source_program_id or '').strip() or not lineage.source_record_ids:
            raise ValueError('PROMOTION_LINEAGE_REQUIRED')
        with self.lock:
            try:
                self.db.execute('INSERT INTO knowledge_promotion_candidates(candidate_id,knowledge_key,title,content,limitations,content_sha256,created,source_program_id,source_record_ids,source_targets) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (candidate.candidate_id,candidate.knowledge_key,candidate.title,candidate.content,candidate.limitations,candidate.content_sha256,candidate.created_at,
                     lineage.source_program_id,json.dumps(list(lineage.source_record_ids),ensure_ascii=False),json.dumps(list(lineage.source_targets),ensure_ascii=False)))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    def get_candidate(self,candidate_id):
        with self.lock:
            row=self.db.execute('SELECT * FROM knowledge_promotion_candidates WHERE candidate_id=?',(str(candidate_id),)).fetchone()
            if not row:return None
            review_row=self.db.execute('SELECT * FROM knowledge_promotion_reviews WHERE candidate_id=?',(str(candidate_id),)).fetchone()
            regression_rows=self.db.execute('SELECT * FROM knowledge_promotion_regressions WHERE candidate_id=? ORDER BY completed,rowid',(str(candidate_id),)).fetchall()
            publication_rows=self.db.execute('SELECT publication_id FROM knowledge_promotion_candidate_publications WHERE candidate_id=? ORDER BY created,publication_id',(str(candidate_id),)).fetchall()
        review=HumanReview(review_row['reviewer_id'],bool(review_row['approved']),float(review_row['reviewed_at'] if 'reviewed_at' in review_row.keys() else review_row['reviewed']),review_row['note'],review_row['actor_type']) if review_row else None
        regressions=tuple(RegressionResult(r['run_id'],r['suite_id'],bool(r['passed']),bool(r['is_synthetic']),float(r['completed'])) for r in regression_rows)
        lineage=RestrictedLineage(row['source_program_id'],tuple(json.loads(row['source_record_ids'] or '[]')),tuple(json.loads(row['source_targets'] or '[]')))
        return PromotionCandidate(row['candidate_id'],row['knowledge_key'],row['title'],row['content'],row['limitations'],row['content_sha256'],float(row['created']),lineage,review,regressions,tuple(r['publication_id'] for r in publication_rows))

    def record_review(self,candidate_id,review):
        if review.actor_type!='human' or not str(review.reviewer_id or '').strip():
            raise PromotionError('HUMAN_REVIEW_REQUIRED')
        with self.lock:
            if not self.db.execute('SELECT 1 FROM knowledge_promotion_candidates WHERE candidate_id=?',(candidate_id,)).fetchone():
                raise PromotionError('PROMOTION_CANDIDATE_NOT_FOUND')
            try:
                self.db.execute('INSERT INTO knowledge_promotion_reviews(candidate_id,reviewer_id,approved,reviewed,note,actor_type) VALUES(?,?,?,?,?,?)',
                    (candidate_id,review.reviewer_id,int(bool(review.approved)),float(review.reviewed_at),str(review.note or ''),'human'))
                self.db.commit()
            except sqlite3.IntegrityError as exc:
                self.db.rollback()
                raise PromotionError('PROMOTION_REVIEW_ALREADY_RECORDED') from exc

    def record_regression_result(self,candidate_id,result):
        if not str(result.run_id or '').strip() or not str(result.suite_id or '').strip():
            raise PromotionError('REGRESSION_PROVENANCE_REQUIRED')
        with self.lock:
            if not self.db.execute('SELECT 1 FROM knowledge_promotion_candidates WHERE candidate_id=?',(candidate_id,)).fetchone():
                raise PromotionError('PROMOTION_CANDIDATE_NOT_FOUND')
            review=self.db.execute('SELECT approved FROM knowledge_promotion_reviews WHERE candidate_id=?',(candidate_id,)).fetchone()
            if not review or not review['approved']:
                raise PromotionError('PROMOTION_HUMAN_APPROVAL_REQUIRED')
            try:
                self.db.execute('INSERT INTO knowledge_promotion_regressions(candidate_id,run_id,suite_id,passed,is_synthetic,completed) VALUES(?,?,?,?,?,?)',
                    (candidate_id,result.run_id,result.suite_id,int(bool(result.passed)),int(bool(result.is_synthetic)),float(result.completed_at)))
                self.db.commit()
            except sqlite3.IntegrityError as exc:
                self.db.rollback()
                raise PromotionError('REGRESSION_RUN_ALREADY_RECORDED') from exc

    @staticmethod
    def _published_knowledge(row):
        if not row:return None
        return PublishedKnowledge(
            publication_id=row['publication_id'],knowledge_key=row['knowledge_key'],version=int(row['version']),
            title=row['title'],content=row['content'],limitations=row['limitations'],content_sha256=row['content_sha256'],
            created_at=float(row['created']),supersedes_id=row['supersedes_id'],status=row['status'],
            revoked_by=row['revoked_by'],revocation_reason=row['revocation_reason'],revoked_at=row['revoked'])

    def latest_publication(self,knowledge_key):
        row=self.db.execute("SELECT * FROM knowledge_publications WHERE knowledge_key=? AND status='active' ORDER BY version DESC LIMIT 1",(knowledge_key,)).fetchone()
        return self._published_knowledge(row)

    def get_publication(self,publication_id):
        row=self.db.execute('SELECT * FROM knowledge_publications WHERE publication_id=?',(publication_id,)).fetchone()
        return self._published_knowledge(row)

    def active_knowledge_publications(self,knowledge_key=None,limit=100):
        """Return public fields for active global knowledge only.

        This query never reads candidate, lineage, review, regression, or
        candidate-publication link tables.
        """
        size=max(1,min(int(limit),1000))
        if knowledge_key:
            rows=self.db.execute("SELECT publication_id,knowledge_key,version,title,content,limitations,content_sha256,created,supersedes_id,status FROM knowledge_publications WHERE status='active' AND knowledge_key=? ORDER BY version DESC LIMIT ?",(knowledge_key,size)).fetchall()
        else:
            rows=self.db.execute("SELECT publication_id,knowledge_key,version,title,content,limitations,content_sha256,created,supersedes_id,status FROM knowledge_publications WHERE status='active' ORDER BY knowledge_key,version DESC LIMIT ?",(size,)).fetchall()
        return [dict(r) for r in rows]

    def publish_version(self,publication,*,candidate_id,expected_previous_id):
        """Atomically validate gates, compare the active head, and publish.

        A revoked historical head is left revoked. In that case the new active
        document receives the next monotonically increasing key version while
        its supersedes link remains empty, since no active publication is being
        superseded.
        """
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                candidate=self.db.execute('SELECT * FROM knowledge_promotion_candidates WHERE candidate_id=?',(candidate_id,)).fetchone()
                if not candidate:raise PromotionError('PROMOTION_CANDIDATE_NOT_FOUND')
                if candidate['knowledge_key']!=publication.knowledge_key or candidate['title']!=publication.title or candidate['content']!=publication.content or candidate['limitations']!=publication.limitations or candidate['content_sha256']!=publication.content_sha256:
                    raise PromotionError('PROMOTION_PUBLICATION_CANDIDATE_MISMATCH')
                review=self.db.execute('SELECT reviewer_id,approved,actor_type FROM knowledge_promotion_reviews WHERE candidate_id=?',(candidate_id,)).fetchone()
                if not review or not review['approved'] or review['actor_type']!='human' or not review['reviewer_id']:
                    raise PromotionError('PROMOTION_HUMAN_APPROVAL_REQUIRED')
                if self.db.execute('SELECT 1 FROM knowledge_promotion_candidate_publications WHERE candidate_id=? LIMIT 1',(candidate_id,)).fetchone():
                    raise PromotionError('PROMOTION_CANDIDATE_ALREADY_PUBLISHED')
                regression=self.db.execute('SELECT passed FROM knowledge_promotion_regressions WHERE candidate_id=? AND is_synthetic=1 ORDER BY completed DESC,rowid DESC LIMIT 1',(candidate_id,)).fetchone()
                if not regression or not regression['passed']:
                    raise PromotionError('PROMOTION_SYNTHETIC_REGRESSION_REQUIRED')

                active=self.db.execute("SELECT * FROM knowledge_publications WHERE knowledge_key=? AND status='active' ORDER BY version DESC LIMIT 1",(publication.knowledge_key,)).fetchone()
                active_id=active['publication_id'] if active else None
                if active_id!=expected_previous_id:
                    raise PromotionConflict('ACTIVE_PUBLICATION_CHANGED')
                if active and (publication.version!=int(active['version'])+1 or publication.supersedes_id!=active_id):
                    raise PromotionConflict('PUBLICATION_VERSION_CHANGED')
                max_version=int(self.db.execute('SELECT COALESCE(MAX(version),0) FROM knowledge_publications WHERE knowledge_key=?',(publication.knowledge_key,)).fetchone()[0] or 0)
                actual_version=int(active['version'])+1 if active else max_version+1
                if not active and max_version==0 and publication.version!=1:
                    raise PromotionConflict('PUBLICATION_VERSION_CHANGED')
                actual=replace(publication,version=actual_version,supersedes_id=active_id)

                if active:
                    self.db.execute("UPDATE knowledge_publications SET status='superseded' WHERE publication_id=? AND status='active'",(active_id,))
                self.db.execute('INSERT INTO knowledge_publications(publication_id,knowledge_key,version,title,content,limitations,content_sha256,created,supersedes_id,status) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (actual.publication_id,actual.knowledge_key,actual.version,actual.title,actual.content,actual.limitations,actual.content_sha256,actual.created_at,actual.supersedes_id,'active'))
                self.db.execute('INSERT INTO knowledge_promotion_candidate_publications(candidate_id,publication_id,created) VALUES(?,?,?)',(candidate_id,actual.publication_id,time.time()))
                self.db.commit()
                return PublishedKnowledge(
                    publication_id=actual.publication_id,knowledge_key=actual.knowledge_key,version=actual.version,
                    title=actual.title,content=actual.content,limitations=actual.limitations,content_sha256=actual.content_sha256,
                    created_at=actual.created_at,supersedes_id=actual.supersedes_id,status='active')
            except Exception:
                self.db.rollback()
                raise

    def revoke_publication(self,publication_id,*,revoked_by,reason,revoked_at):
        actor=str(revoked_by or '').strip(); explanation=str(reason or '').strip()
        if not actor or not explanation:raise PromotionError('HUMAN_REVOCATION_REASON_REQUIRED')
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                row=self.db.execute('SELECT * FROM knowledge_publications WHERE publication_id=?',(publication_id,)).fetchone()
                if not row:raise PromotionError('PUBLISHED_KNOWLEDGE_NOT_FOUND')
                if row['status']!='active':raise PromotionError('PUBLICATION_NOT_ACTIVE')
                self.db.execute("UPDATE knowledge_publications SET status='revoked',revoked_by=?,revocation_reason=?,revoked=? WHERE publication_id=? AND status='active'",
                    (actor,explanation,float(revoked_at),publication_id))
                revoked=self.db.execute('SELECT * FROM knowledge_publications WHERE publication_id=?',(publication_id,)).fetchone()
                self.db.commit()
                return self._published_knowledge(revoked)
            except Exception:
                self.db.rollback()
                raise
