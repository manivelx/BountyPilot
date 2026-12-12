import json
from app.store import Store
from app.memory import MemoryManager

def test_program_memory_is_persistent_relevant_and_provenance_aware(tmp_path):
    s=Store(str(tmp_path/'m.sqlite'))
    s.create_program(id='p1',name='Program',briefing='In Scope example.com')
    s.mission(id='r1',name='Run 1',goal='dns',config={'program_details':'In Scope example.com'},state='ACTIVE',program_id='p1')
    s.mission(id='r2',name='Run 2',goal='api',config={'program_details':'In Scope example.com'},state='ACTIVE',program_id='p1')
    mm=MemoryManager(s)
    mm.sync_run_summary('r1',{'cycle':1,'work_package_id':'wp-1','result':'example.com resolved','important_evidence_ids':['ev-1']})
    mm.sync_run_summary('r2',{'cycle':2,'work_package_id':'wp-2','result':'api endpoint observed','important_evidence_ids':['ev-2']})
    got=mm.retrieve('r2','api endpoint',limit=5)
    assert any(x['title'].startswith('Run 2') for x in got)
    allmem=s.memory_items('r2',program=True)
    assert len(allmem)==2
    assert 'ev-1' in next(x for x in allmem if x['title'].startswith('Run 1'))['evidence_ids']

def test_memory_never_replaces_raw_evidence(tmp_path):
    s=Store(str(tmp_path/'m.sqlite'))
    s.mission(id='r',name='Run',goal='x',config={},state='ACTIVE')
    mm=MemoryManager(s)
    mm.upsert('r','run','summary','compressed',evidence_ids=['ev-1'])
    s.setkv('r','raw_evidence_marker','raw remains authoritative')
    assert s.getkv('r','raw_evidence_marker')=='raw remains authoritative'
    assert s.memory_items('r')[0]['evidence_ids']==['ev-1']


def test_memory_hybrid_retrieval_and_graph_links(tmp_path):
    s=Store(str(tmp_path/'hybrid.sqlite'))
    s.create_program(id='p1',name='Program',briefing='In Scope api.example.com')
    s.mission(id='r1',name='Run 1',goal='api',config={'program_details':'In Scope api.example.com'},state='ACTIVE',program_id='p1')
    mm=MemoryManager(s)
    mm.upsert('r1','finding','Authenticated API finding','JWT endpoint exposes account metadata',source_ids=['finding-1'],evidence_ids=['ev-1'],confidence=.95)
    mm.upsert('r1','operator','Operator instruction','Prioritize authenticated API review',source_ids=['event-1'])
    got=mm.retrieve('r1','authenticated API JWT',limit=3)
    assert got and got[0]['kind']=='finding'
    graph=mm.graph('r1',[got[0]['memory_id']])
    assert any(x['relation']=='supported_by' and x['target_id']=='ev-1' for x in graph)
    assert any(x['relation']=='derived_from' and x['target_id']=='finding-1' for x in graph)


def test_memory_program_snapshot_is_bounded_and_cross_run(tmp_path):
    s=Store(str(tmp_path/'snapshot.sqlite'))
    s.create_program(id='p1',name='Program',briefing='Scope example.com')
    s.mission(id='r1',name='Run 1',goal='dns',config={'program_details':'Scope example.com'},state='ACTIVE',program_id='p1')
    mm=MemoryManager(s)
    mm.sync_program_snapshot('r1',{'program_id':'p1','active_run_id':'r1','cycle':12,'coverage':['dns','http'],'unresolved':['auth'],'evidence_ids':['ev-12']})
    packet=mm.program_memory('r1','dns auth coverage',budget_chars=1200)
    assert packet and all('raw evidence' not in x['content'].lower() for x in packet)
    assert s.memory_stats('r1')['items'] == 1


def test_memory_fts_survives_store_reopen(tmp_path):
    path=tmp_path/'reopen.sqlite'
    s=Store(str(path)); s.create_program(id='p1',name='Program',briefing='Scope')
    s.mission(id='r1',name='Run',goal='x',config={},state='ACTIVE',program_id='p1')
    MemoryManager(s).upsert('r1','run','API enumeration','api inventory discovered',source_ids=['wp-1'])
    s.db.close()
    s2=Store(str(path))
    got=MemoryManager(s2).retrieve('r1','api inventory',limit=3)
    assert got and got[0]['title']=='API enumeration'

def test_memory_semantic_cosine_ranking_without_external_model(tmp_path):
    s=Store(str(tmp_path/'semantic.sqlite'))
    s.create_program(id='p1',name='Program',briefing='Scope')
    s.mission(id='r1',name='Run',goal='api',config={},state='ACTIVE',program_id='p1')
    mm=MemoryManager(s)
    mm.upsert('r1','finding','Token auth','JWT bearer authentication endpoint',source_ids=['f1'])
    mm.upsert('r1','finding','Database','SQL database backup',source_ids=['f2'])
    a=s.memory_items('r1',program=True)
    by={x['title']:x['memory_id'] for x in a}
    s.memory_set_embedding(by['Token auth'],[1.0,0.0])
    s.memory_set_embedding(by['Database'],[0.0,1.0])
    mm._query_embedding=('r1','token', [0.99,0.01], 9999999999)
    got=mm.retrieve('r1','token',limit=2)
    assert got[0]['title']=='Token auth'
    assert got[0]['semantic_score']>got[1]['semantic_score']


def test_memory_has_explicit_layers_and_working_state(tmp_path):
    s=Store(str(tmp_path/'layers.sqlite'))
    s.create_program(id='p1',name='Program',briefing='Scope')
    s.mission(id='r1',name='Run',goal='api',config={},state='ACTIVE',program_id='p1')
    mm=MemoryManager(s)
    mm.sync_working_state('r1',{'cycle':2,'coverage':['api'],'evidence_ids':['ev-2']})
    mm.sync_decision('r1',2,'Continue API review','auth',['api'],['oauth'])
    rows=s.memory_items('r1',program=True)
    layers={x['kind']:x['layer'] for x in rows}
    assert layers['working']=='working'
    assert layers['decision']=='episodic'

def test_context_packet_is_bounded_and_touches_retrieved_memory(tmp_path):
    s=Store(str(tmp_path/'packet.sqlite'))
    s.create_program(id='p1',name='Program',briefing='Scope')
    s.mission(id='r1',name='Run',goal='api',config={},state='ACTIVE',program_id='p1')
    mm=MemoryManager(s)
    mm.upsert('r1','finding','JWT','JWT bearer authentication API',source_ids=['f1'],evidence_ids=['ev1'])
    packet=mm.context_packet('r1','bearer authentication',budget_chars=700,retrieval_limit=4)
    assert packet['count']>=1
    assert packet['chars']<=700
    row=s.memory_items('r1',program=True)[0]
    assert row['access_count']>=1

def test_memory_qwen_curator_is_not_part_of_memory_engine():
    assert not hasattr(MemoryManager,'curate_with_qwen')

def test_original_briefing_is_persisted_before_master_intake(tmp_path):
    import asyncio
    from app.store import Store
    from app.events import EventBus
    from app.scope import Scope
    from app.policy import Policy
    from app.tools import ToolGateway
    from app.engine import Engine
    class Model:
        local_enabled=False
    briefing='FULL ORIGINAL BRIEFING: only example.com is authorized; do not touch other.example.'
    s=Store(str(tmp_path/'briefing.sqlite')); b=EventBus(s); p=Policy(Scope('example.com'),{})
    e=Engine(s,b,p,ToolGateway(p,b,s),Model())
    mid=asyncio.run(e.create('P','g',{'network_scope':'example.com','program_details':briefing},program_id=None))
    rows=s.memory_items(mid)
    item=next(x for x in rows if x['title']=='Original Program Briefing')
    assert item['content']==briefing
    assert s.getkv(mid,'original_briefing_persisted') is True
    assert s.getkv(mid,'original_briefing_sha256')


def test_mutating_memory_invalidates_stale_embedding(tmp_path):
    s=Store(str(tmp_path/'stale-embedding.sqlite'))
    s.mission(id='r1',name='Run',goal='x',config={},state='ACTIVE')
    mm=MemoryManager(s)
    mm.sync_working_state('r1',{'cycle':1,'topic':'alpha'})
    row=s.memory_items('r1')[0]
    s.memory_set_embedding(row['memory_id'],[1.0,0.0])
    mm.sync_working_state('r1',{'cycle':2,'topic':'beta'})
    refreshed=s.db.execute('SELECT content,embedding FROM memory_items WHERE memory_id=?',(row['memory_id'],)).fetchone()
    assert '"beta"' in refreshed['content']
    assert refreshed['embedding'] is None

def test_worker_memory_persists_and_is_bounded(tmp_path):
    from app.store import Store
    from app.memory import MemoryManager
    s=Store(str(tmp_path/'worker.sqlite'))
    m=MemoryManager(s)
    m.sync_worker_observation('m1',1,'wp-1','Enumerated the web service','status note',[{'task_id':'t1','tool':'network.httpx','ok':True,'summary':'200 OK'}],['Observed login endpoint'],'')
    m.sync_worker_observation('m1',2,'wp-2','Discovered API routes','second note',[{'task_id':'t2','tool':'network.http_get','ok':True,'summary':'API response'}],[],'')
    packet=m.worker_context_packet('m1','API routes web service',budget_chars=3000,retrieval_limit=8)
    assert packet['count']>=1
    assert any(x['kind']=='worker' for x in packet['memories'])
    assert all('private' not in x['content'].lower() for x in packet['memories'])
    assert packet['chars']<=3000

def test_worker_memory_semantic_embedding_path(tmp_path):
    import asyncio
    from app.store import Store
    from app.memory import MemoryManager
    class EmbedModel:
        embedding_enabled=True
        async def embed(self,mid,texts,cycle=None):
            return [[1.0,0.0] for _ in texts]
    async def run():
        s=Store(str(tmp_path/'semantic-worker.sqlite'));m=MemoryManager(s);model=EmbedModel()
        s.mission(id='m1',name='Semantic',goal='test',scope='example.com',config={'network_scope':'example.com'},state='BOOT')
        m.sync_worker_observation('m1',1,'wp-1','JWT token workflow discovered','',[],[],'')
        await m.index_pending_embeddings('m1',model,program=True,limit=10,cycle=1)
        ok=await m.prepare_semantic_query('m1','authentication token workflow',model,cycle=2)
        packet=m.worker_context_packet('m1','authentication token workflow',budget_chars=3000,retrieval_limit=5)
        assert ok and packet['count']>=1
        assert packet['memories'][0]['kind']=='worker'
    asyncio.run(run())


def test_memory_embeddings_default_to_enabled(monkeypatch):
    monkeypatch.delenv('MEMORY_EMBEDDING_ENABLED', raising=False)
    from app.model import ModelGateway
    class B:
        async def emit(self,*a,**k): pass
    assert ModelGateway(B()).embedding_enabled is True


def _prog_store(tmp_path, name='c.sqlite'):
    s=Store(str(tmp_path/name))
    s.create_program(id='p1',name='Program',briefing='In Scope example.com')
    s.mission(id='r1',name='Run 1',goal='x',config={'program_details':'In Scope example.com'},state='ACTIVE',program_id='p1')
    s.mission(id='r2',name='Run 2',goal='x',config={'program_details':'In Scope example.com'},state='ACTIVE',program_id='p1')
    return s


def test_conflicting_contradiction_key_supersedes_older_memory(tmp_path):
    s=_prog_store(tmp_path)
    mm=MemoryManager(s)
    mm.sync_temporal('r1','WAF status old','example.com has no WAF',source_ids=['obs-1'],contradiction_key='waf:example.com')
    mm.sync_temporal('r2','WAF status new','example.com is behind a WAF',source_ids=['obs-2'],contradiction_key='waf:example.com')
    rows={x['title']:x for x in s.memory_items('r1',program=True)}
    assert rows['WAF status old']['temporal_state']=='superseded'
    assert rows['WAF status old']['valid_to'] is not None
    assert rows['WAF status new']['temporal_state']=='active'
    got=mm.retrieve('r1','WAF example.com',limit=5)
    titles=[x['title'] for x in got]
    assert 'WAF status new' in titles and 'WAF status old' not in titles


def test_identical_content_does_not_supersede(tmp_path):
    s=_prog_store(tmp_path,'same.sqlite')
    mm=MemoryManager(s)
    mm.sync_temporal('r1','WAF a','example.com is behind a WAF',source_ids=['obs-1'],contradiction_key='waf:x')
    mm.sync_temporal('r1','WAF a','example.com is behind a WAF',source_ids=['obs-2'],contradiction_key='waf:x')
    assert all(x['temporal_state']!='superseded' for x in s.memory_items('r1',program=True))


def test_contradiction_key_is_scoped_to_program(tmp_path):
    s=_prog_store(tmp_path,'scope.sqlite')
    s.create_program(id='p2',name='Other',briefing='In Scope other.com')
    s.mission(id='r3',name='Run 3',goal='x',config={'program_details':'In Scope other.com'},state='ACTIVE',program_id='p2')
    mm=MemoryManager(s)
    mm.sync_temporal('r1','WAF p1','p1 has no WAF',source_ids=['obs-1'],contradiction_key='waf:shared')
    mm.sync_temporal('r3','WAF p2','p2 has a WAF',source_ids=['obs-2'],contradiction_key='waf:shared')
    assert s.memory_items('r1',program=True)[0]['temporal_state']=='active'
    assert s.memory_items('r3',program=True)[0]['temporal_state']=='active'


def test_re_upserting_same_memory_never_supersedes_itself(tmp_path):
    s=_prog_store(tmp_path,'self.sqlite')
    mm=MemoryManager(s)
    mm.sync_briefing('r1','In Scope example.com v1',program_id='p1')
    mm.sync_briefing('r1','In Scope example.com v2',program_id='p1')
    rows=[x for x in s.memory_items('r1',program=True) if x['kind']=='program']
    assert len(rows)==1 and rows[0]['temporal_state'] in ('','active')


def test_superseded_memory_stays_out_of_fts_after_reopen(tmp_path):
    s=_prog_store(tmp_path,'fts.sqlite')
    mm=MemoryManager(s)
    mm.sync_temporal('r1','Old claim','zebra unique token',source_ids=['obs-1'],contradiction_key='k:1')
    mm.sync_temporal('r1','New claim','giraffe unique token',source_ids=['obs-2'],contradiction_key='k:1')
    s2=Store(str(tmp_path/'fts.sqlite'))
    n=s2.db.execute("SELECT COUNT(*) FROM memory_fts WHERE title='Old claim'").fetchone()[0]
    assert n==0
