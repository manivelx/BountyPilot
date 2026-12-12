from app.store import Store
from app.models import Task

def test_store_roundtrip(tmp_path):
    s=Store(str(tmp_path/'a.db')); s.mission(id='m1',name='x',goal='g',scope='x',config={},state='BOOT'); t=Task('dns','DNS','x'); s.save_task('m1',t); assert len(s.tasks('m1'))==1

def test_store_concurrent_events_do_not_deadlock(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from app.store import Store
    s=Store(str(tmp_path/'concurrent.sqlite'))
    s.mission(id='m',name='x',goal='g',scope='example.com',config={},state='BOOT')
    def write(i):
        s.event('m','test.event',{'i':i})
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(write,range(80)))
    assert len(s.events('m'))==80
    assert s.status()['integrity_check']=='ok'
