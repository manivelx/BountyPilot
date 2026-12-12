import hashlib
import json
import re
import time
import math
import array


class MemoryManager:
    """Hierarchical, provenance-aware contextual memory for the stateless Master.

    The database is the long-term memory layer. Raw evidence/events stay authoritative;
    memory items are derived, searchable views with provenance and graph links. This
    deliberately retrieves relevant history instead of replaying the entire database.

    Scope contract: retrieval is program-scoped. A mission is the execution handle,
    but its owning program is the hard memory boundary. Memory IDs are namespaced by
    that program so identical records from different programs cannot overwrite each
    other. Reusable tool knowledge lives in ToolKnowledgeRAG, not program memory.
    """

    STOP = set(
        "the a an and or to of for in on with from is are was were be this that as by into at"
        " then than have has had do does did not no only very can could should would may might"
        " use using used next current previous result results task tasks work package package"
        .split()
    )
    LAYER = {
        'working': 'working', 'run': 'episodic', 'finding': 'semantic', 'decision': 'episodic',
        'authorization': 'procedural', 'program': 'semantic', 'operator': 'working',
        'tool': 'procedural', 'artifact': 'semantic', 'conversation': 'episodic',
        'entity': 'semantic', 'temporal': 'temporal', 'semantic': 'semantic'
    }
    AUTHORITY = {
        "authorization": 1.40,
        "decision": 1.30,
        "finding": 1.25,
        "program": 1.20,
        "run": 1.05,
        "operator": 1.15,
        "tool": 1.00,
        "artifact": 1.00,
        "conversation": 0.90,
    }

    def __init__(self, store):
        self.s = store

    def _tokens(self, text):
        return {
            x
            for x in re.findall(r"[a-z0-9_./:-]{2,}", str(text).lower())
            if x not in self.STOP
        }

    def _fts_tokens(self, text):
        # Keep FTS MATCH input conservative; ranking still uses the richer tokenizer.
        return [x for x in re.findall(r"[a-z0-9_]{2,}", str(text).lower()) if x not in self.STOP]

    def _score(self, item, query, now, fts_rank=None):
        q = self._tokens(query)
        t = self._tokens(item.get("content", "") + " " + item.get("title", ""))
        overlap = len(q & t)
        phrase_bonus = 2.0 if query and str(query).strip().lower() in (
            str(item.get("content", "")) + " " + str(item.get("title", ""))
        ).lower() else 0.0
        age_days = max(0.0, (now - float(item.get("updated", now))) / 86400.0)
        recency = max(0.0, 1.0 - age_days / 45.0)
        confidence = min(1.0, max(0.0, float(item.get("confidence", 1.0))))
        evidence_bonus = 1.2 if item.get("evidence_ids") else 0.0
        authority = self.AUTHORITY.get(item.get("kind"), 0.8)
        layer_bonus = {'working':0.55,'semantic':0.45,'procedural':0.40,'temporal':0.35,'episodic':0.30}.get(item.get('layer'),0.2)
        temporal_penalty = 0.0 if item.get('temporal_state') in {'','active','unknown'} else -0.25
        access_bonus = min(0.5, math.log1p(max(0,int(item.get('access_count',0))))*0.08)
        # FTS5 bm25 is negative; convert it into a small positive candidate bonus.
        fts_bonus = max(0.0, min(2.0, -float(fts_rank))) if fts_rank is not None else 0.0
        return overlap * 3.0 + phrase_bonus + recency * 0.8 + confidence * 0.8 + evidence_bonus + authority + layer_bonus + access_bonus + temporal_penalty + fts_bonus

    def _scope_key(self, mid):
        # Program is the hard memory boundary. A mission belongs to exactly one
        # program, and memory IDs are namespaced by that program so identical
        # source/title combinations can never overwrite another program's memory.
        mission = self.s.get_mission(mid)
        if mission:
            return str(mission['program_id'] or f"mission:{mid}")
        return f"mission:{mid}"

    def _identity(self, mid, kind, title, source_ids):
        primary = next((str(x) for x in (source_ids or []) if str(x)), "")
        scope = self._scope_key(mid)
        basis = f"{scope}|{kind}|{primary}|{title}" if primary else f"{scope}|{kind}|{title}"
        return "mem-" + hashlib.sha256(basis.encode()).hexdigest()[:24]

    def link(self, mid, memory_id, relation, target_type, target_id):
        if not memory_id or not target_id:
            return
        self.s.memory_link(mid, memory_id, relation, target_type, str(target_id))

    def upsert(
        self,
        mid,
        kind,
        title,
        content,
        source_ids=None,
        evidence_ids=None,
        confidence=1.0,
        links=None,
        semantic_terms=None,
        temporal_state='',
        layer=None,
        valid_from=None,
        valid_to=None,
        contradiction_key='',
    ):
        source_ids = [str(x) for x in (source_ids or []) if str(x)]
        evidence_ids = [str(x) for x in (evidence_ids or []) if str(x)]
        item = {
            "memory_id": self._identity(mid, kind, title, source_ids),
            "kind": str(kind),
            "title": str(title),
            "content": str(content),
            "source_ids": source_ids,
            "evidence_ids": evidence_ids,
            "confidence": float(confidence),
            "updated": time.time(),
            "content_hash": hashlib.sha256((str(title)+'\n'+str(content)+'\n'+' '.join(str(x) for x in (semantic_terms or []))).encode()).hexdigest(),
            "semantic_terms": " ".join(str(x) for x in (semantic_terms or []) if str(x).strip()),
            "temporal_state": str(temporal_state or ""),
            "layer": str(layer or self.LAYER.get(str(kind),'episodic')),
            "valid_from": valid_from,
            "valid_to": valid_to,
            "contradiction_key": str(contradiction_key or ''),
        }
        self.s.memory_upsert(mid, item)
        for source_id in source_ids:
            self.link(mid, item["memory_id"], "derived_from", "source", source_id)
        for evidence_id in evidence_ids:
            self.link(mid, item["memory_id"], "supported_by", "evidence", evidence_id)
        for relation, target_type, target_id in links or []:
            self.link(mid, item["memory_id"], relation, target_type, target_id)
        return item

    def sync_briefing(self, mid, briefing, program_id=None):
        """Persist the exact original Program Briefing before the first Master call."""
        text=str(briefing or '')
        if not text.strip():
            return None
        digest=hashlib.sha256(text.encode()).hexdigest()
        return self.upsert(
            mid,
            "program",
            "Original Program Briefing",
            text,
            source_ids=[f"program-briefing:{program_id or mid}", f"sha256:{digest}"],
            confidence=1.0,
            layer="semantic",
            contradiction_key=f"original-briefing:{program_id or mid}",
        )

    def sync_run_summary(self, mid, summary):
        cycle = summary.get("cycle")
        wp = summary.get("work_package_id", f"wp-{cycle}")
        content = json.dumps(summary, ensure_ascii=False, sort_keys=True, default=str)
        return self.upsert(
            mid,
            "run",
            f"Run {cycle} · {wp}",
            content,
            source_ids=[wp],
            evidence_ids=summary.get("important_evidence_ids", []),
            confidence=1.0,
        )

    def sync_authorization(self, mid, decision):
        did = decision.get("decision_id", "")
        return self.upsert(
            mid,
            "authorization",
            f"Authorization {decision.get('status', '').upper()} · {decision.get('target', '')}",
            json.dumps(decision, ensure_ascii=False, sort_keys=True, default=str),
            source_ids=[did],
            confidence=1.0,
        )

    def sync_finding(self, mid, finding):
        fid = finding.get("id", "")
        return self.upsert(
            mid,
            "finding",
            finding.get("title", "Finding"),
            json.dumps(finding, ensure_ascii=False, sort_keys=True, default=str),
            source_ids=[fid],
            evidence_ids=finding.get("evidence_ids", []),
            confidence=finding.get("confidence", 0),
        )

    def sync_decision(self, mid, cycle, decision_summary, cycle_goal, coverage=None, unresolved=None, source_id=None):
        payload = {
            'cycle': cycle,
            'decision_summary': str(decision_summary or ''),
            'cycle_goal': str(cycle_goal or ''),
            'coverage': list(coverage or []),
            'unresolved': list(unresolved or []),
        }
        return self.upsert(
            mid,
            'decision',
            f'Master decision · cycle {cycle}',
            json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
            source_ids=[source_id or f'master-decision-{cycle}'],
            confidence=1.0,
        )

    def sync_program_snapshot(self, mid, snapshot):
        return self.upsert(
            mid,
            "program",
            "Program Memory Snapshot",
            json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str),
            source_ids=["program-snapshot"],
            evidence_ids=snapshot.get("evidence_ids", []),
            confidence=1.0,
        )

    def sync_operator_message(self, mid, message, event_id=None):
        text = str(message or "").strip()
        if not text:
            return None
        return self.upsert(
            mid,
            "operator",
            "Operator instruction",
            text,
            source_ids=[event_id or hashlib.sha256(text.encode()).hexdigest()[:16]],
            confidence=1.0,
        )

    def sync_worker_observation(self, mid, cycle, work_package_id, execution_summary='', notes='', tool_calls=None, suggestions=None, decision_required=''):
        """Persist compact Worker episodic memory across cycles.

        This is operational state, not private reasoning. Raw tool output remains in
        evidence storage; the Worker memory contains only a bounded durable summary
        that can be retrieved by later Work Packages.
        """
        payload={
            'cycle':int(cycle or 0),
            'work_package_id':str(work_package_id or ''),
            'execution_summary':str(execution_summary or ''),
            'notes':str(notes or ''),
            'tool_calls':list(tool_calls or [])[:32],
            'suggestions_for_master':list(suggestions or [])[:16],
            'decision_required':str(decision_required or ''),
        }
        return self.upsert(
            mid,'worker',f'Worker observation · cycle {payload["cycle"]}',
            json.dumps(payload,ensure_ascii=False,sort_keys=True,default=str),
            source_ids=[str(work_package_id or f'worker-cycle-{payload["cycle"]}')],
            confidence=1.0,layer='episodic'
        )

    def worker_context_packet(self, mid, query='', budget_chars=5000, retrieval_limit=12):
        """Compile bounded cross-cycle Worker memory without private reasoning or raw evidence."""
        rows=self.retrieve(mid,query,limit=max(1,retrieval_limit),program=True)
        allowed={'worker','run','tool','finding','operator','decision','program','temporal'}
        rows=[x for x in rows if x.get('kind') in allowed]
        priority={'worker':5,'working':5,'finding':4,'decision':4,'operator':4,'run':3,'program':3,'tool':2,'temporal':2}
        rows=sorted(rows,key=lambda x:(priority.get(x.get('kind'),0),float(x.get('retrieval_score',0))),reverse=True)
        packet=[];used=0
        for x in rows:
            block={'memory_id':x['memory_id'],'kind':x['kind'],'layer':x.get('layer','episodic'),'title':x['title'],'content':x['content'],
                   'source_ids':x['source_ids'],'evidence_ids':x['evidence_ids'],'confidence':x['confidence'],'retrieval_score':x.get('retrieval_score',0)}
            encoded=json.dumps(block,ensure_ascii=False,default=str)
            if used+len(encoded)>budget_chars:continue
            packet.append(block);used+=len(encoded)
        self.s.memory_touch([x['memory_id'] for x in packet])
        return {'memories':packet,'query':query,'chars':used,'count':len(packet),'budget_chars':budget_chars}

    def sync_tool_observation(self, mid, tool, observation, source_id, evidence_ids=None):
        return self.upsert(
            mid,
            "tool",
            f"Tool observation · {tool}",
            json.dumps(observation, ensure_ascii=False, sort_keys=True, default=str),
            source_ids=[source_id],
            evidence_ids=evidence_ids or [],
            confidence=1.0,
        )

    def sync_working_state(self, mid, state):
        """Maintain one compact mutable working-memory record per active run."""
        if not isinstance(state, dict):
            return None
        content=json.dumps(state, ensure_ascii=False, sort_keys=True, default=str)
        return self.upsert(mid,'working','Current Working State',content,
                           source_ids=['working-state'],
                           evidence_ids=state.get('evidence_ids',[]),
                           confidence=1.0, layer='working', temporal_state='active')

    def sync_temporal(self, mid, title, content, source_ids=None, evidence_ids=None, confidence=1.0, contradiction_key=''):
        return self.upsert(mid,'temporal',title,content,source_ids=source_ids,evidence_ids=evidence_ids,
                           confidence=confidence,layer='temporal',temporal_state='active',contradiction_key=contradiction_key)

    def context_packet(self, mid, query='', budget_chars=7000, retrieval_limit=18):
        """Compile the smallest useful state for a stateless Master request.

        This is the application-level stateful facade: the Router stays stateless, while
        BountyPilot reconstructs working/episodic/semantic/procedural/temporal memory and
        sends only the relevant bounded packet. Stable fields should remain prefix-stable
        so Azure prompt caching can reuse them when the same underlying model is retained.
        """
        rows=self.retrieve(mid,query,limit=max(1,retrieval_limit),program=True)
        # Prefer one working state plus the highest-authority evidence-backed memories.
        priority={'working':4,'authorization':4,'finding':4,'decision':3,'temporal':3,'semantic':2,'program':2,'tool':1,'run':1,'operator':2}
        rows=sorted(rows,key=lambda x:(priority.get(x.get('kind'),0),float(x.get('retrieval_score',0))),reverse=True)
        packet=[]; used=0
        for x in rows:
            block={'memory_id':x['memory_id'],'layer':x.get('layer','episodic'),'kind':x['kind'],'title':x['title'],
                   'content':x['content'],'source_ids':x['source_ids'],'evidence_ids':x['evidence_ids'],
                   'confidence':x['confidence'],'temporal_state':x.get('temporal_state',''),'retrieval_score':x.get('retrieval_score',0)}
            encoded=json.dumps(block,ensure_ascii=False,default=str)
            if used+len(encoded)>budget_chars: continue
            packet.append(block); used+=len(encoded)
        self.s.memory_touch([x['memory_id'] for x in packet])
        return {'memories':packet,'query':query,'chars':used,'count':len(packet),
                'layers':{layer:sum(1 for x in packet if x.get('layer')==layer) for layer in {'working','episodic','semantic','procedural','temporal'}},
                'budget_chars':budget_chars}

    async def index_pending_embeddings(self, mid, model, program=True, limit=16, cycle=None):
        if not getattr(model,'embedding_enabled',False): return 0
        rows=self.s.memory_pending_embeddings(mid,program=program,limit=limit)
        if not rows: return 0
        texts=[str(r['title'])+'\n'+str(r['content'])+'\n'+str(r['semantic_terms'] or '') for r in rows]
        vectors=await model.embed(mid,texts,cycle=cycle)
        count=0
        for row,vec in zip(rows,vectors):
            if vec:
                self.s.memory_set_embedding(row['memory_id'],vec); count+=1
        return count

    async def prepare_semantic_query(self, mid, query, model, cycle=None):
        if not getattr(model,'embedding_enabled',False) or not str(query).strip(): return False
        vecs=await model.embed(mid,[str(query)],cycle=cycle)
        if not vecs: return False
        self._query_embedding=(mid,str(query),vecs[0],time.time())
        return True

    @staticmethod
    def _cosine(a,b):
        if not a or not b or len(a)!=len(b): return 0.0
        dot=na=nb=0.0
        for x,y in zip(a,b):
            fx=float(x); fy=float(y); dot+=fx*fy; na+=fx*fx; nb+=fy*fy
        if na<=0 or nb<=0: return 0.0
        return dot/math.sqrt(na*nb)

    def _semantic_scores(self, mid, query, program=True, limit=120):
        q=getattr(self,'_query_embedding',None)
        if not q or q[0]!=mid or q[1]!=str(query) or time.time()-q[3]>60: return {}
        try: qv=q[2]
        except Exception: return {}
        rows=self.s.memory_embedding_rows(mid,program=program,limit=100000)
        scores={}
        for r in rows:
            try: vec=array.array('f'); vec.frombytes(r['embedding']); scores[r['memory_id']]=self._cosine(qv,vec)
            except Exception: continue
        return dict(sorted(scores.items(),key=lambda kv:kv[1],reverse=True)[:max(1,limit)])

    def retrieve(self, mid, query, limit=12, program=True):
        now = time.time()
        candidates = self.s.memory_search_candidates(mid, query, program=program, limit=max(40, limit * 8))
        retired={'superseded','retracted'}
        candidates=[(x,rank) for x,rank in candidates if str(x.get('temporal_state') or '') not in retired]
        by_id={x['memory_id']:x for x in self.s.memory_items(mid,program=program) if str(x.get('temporal_state') or '') not in retired}
        semantic=self._semantic_scores(mid,query,program=program,limit=max(80,limit*10))
        for memory_id in semantic:
            if memory_id in by_id and all(memory_id != pair[0]['memory_id'] for pair in candidates): candidates.append((by_id[memory_id],None))
        if not candidates:
            candidates = [(x, None) for x in by_id.values()]
        def hybrid(pair):
            base=self._score(pair[0],query,now,pair[1])
            sem=semantic.get(pair[0]['memory_id'],0.0)
            return base + max(0.0,sem)*6.0
        ranked = sorted(candidates, key=hybrid, reverse=True)
        out = []
        seen = set()
        for item, fts_rank in ranked:
            if item["memory_id"] in seen:
                continue
            score = self._score(item, query, now, fts_rank)
            if query and score <= 0:
                continue
            item = dict(item)
            item["semantic_score"] = round(float(semantic.get(item['memory_id'],0.0)),4) if 'semantic' in locals() else 0.0
            item["retrieval_score"] = round(score + item['semantic_score']*6.0, 4)
            out.append(item)
            seen.add(item["memory_id"])
            if len(out) >= max(1, limit):
                break
        return out

    def program_memory(self, mid, query="", budget_chars=9000):
        """Return a bounded contextual-memory packet, never raw evidence bodies."""
        rows = self.retrieve(mid, query, limit=36, program=True)
        out = []
        used = 0
        for x in rows:
            block = {
                "memory_id": x["memory_id"],
                "kind": x["kind"],
                "title": x["title"],
                "content": x["content"],
                "source_ids": x["source_ids"],
                "evidence_ids": x["evidence_ids"],
                "confidence": x["confidence"],
                "layer": x.get("layer","episodic"),
                "temporal_state": x.get("temporal_state",""),
                "retrieval_score": x.get("retrieval_score", 0),
            }
            encoded = json.dumps(block, ensure_ascii=False, default=str)
            if used + len(encoded) > budget_chars:
                continue
            out.append(block)
            used += len(encoded)
        return out

    def graph(self, mid, memory_ids=None, limit=200):
        return self.s.memory_graph(mid, memory_ids=memory_ids, limit=limit)

    def stats(self, mid):
        return self.s.memory_stats(mid)
