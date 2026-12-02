"""Behavioral scheduling tests: independence, release-before-local, FIFO and cancellation."""
from pathlib import Path
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from app.scheduler import Stage, ClaimFolder, PipelineScheduler, platform_of
from app.settings import Settings
from app.store import Store
from app.worker import Worker, Cancelled


class QueueTests(unittest.TestCase):
    def test_youtube_plan_local_work_uses_local_lane_and_releases_proxy(self):
        from app.scheduler import LocalWork
        yt=Mock()
        yt.resolve.return_value=({'id':'aqz-KE-bpKQ','title':'Fixture','channel':'Channel','channel_id':'UC1',
                                   'upload_date':'20261112','webpage_url':'https://youtu.be/aqz-KE-bpKQ'},False,'proxy')
        self.worker.youtube=yt
        tid=self.store.add('https://youtu.be/aqz-KE-bpKQ',{'items':['video','meta']})
        stages=[]
        def download(worker,t,*args):
            stages.append(self.store.get(t.id)['phase'])
            def merge():
                stages.append(self.store.get(t.id)['phase'])
                return {'note':'fixture'}
            return worker.local(t,merge,'合并测试')
        with patch('app.yt_task._media',side_effect=download):
            self.worker.start()
            deadline=time.monotonic()+4
            while self.store.get(tid)['status'] not in ('done','failed','partial') and time.monotonic()<deadline:
                threading.Event().wait(.02)
            self.assertEqual(self.store.get(tid)['status'],'done')
            self.assertEqual(stages,['downloading','processing'])
            yt.ninja.release.assert_called_once()
            self.assertTrue(list(self.root.rglob('metadata.json')))

    def test_real_bili_plan_hands_local_stages_back_to_scheduler(self):
        network_finished=threading.Event();local_started=threading.Event()
        client=Mock();client.fork.return_value=client
        client.resolve.return_value=('BV1Ss411o7Fb',None)
        client.view.return_value={'title':'Fixture','aid':1,'pubdate':0,'owner':{'name':'UP','mid':1},
                                  'pages':[{'page':1,'cid':2,'part':'P1'}]}
        client.nav.return_value={'login':False}
        client.subtitle_tracks.return_value={'state':'none','tracks':[]}
        client.subtitles.return_value=[]
        def media(child,t,*args):
            network_finished.set()
            def finish():
                local_started.set()
                phase=self.store.get(t.id)['phase']
                self.assertEqual(phase,'processing')
                return {'note':'fixture saved'}
            return child.local(t,finish,'合并测试')
        self.worker.client=client
        tid=self.store.add('BV1Ss411o7Fb',{'items':['video','subtitle']})
        with patch.object(Worker,'media',media):
            self.worker.start()
            self.assertTrue(network_finished.wait(3));self.assertTrue(local_started.wait(3))
            deadline=time.monotonic()+3
            while self.store.get(tid)['status']=='running' and time.monotonic()<deadline:threading.Event().wait(.02)
            self.assertEqual(self.store.get(tid)['status'],'done')
            self.assertEqual(self.store.get(tid)['results']['subtitle']['status'],'none')

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.store=Store(self.root/'tasks.sqlite')
        self.settings={'concurrency_bili':1,'concurrency_youtube':1,'concurrency_local':1}
        self.worker=Worker(self.store,Mock(),self.root,self.settings)
        self.gates=[]

    def tearDown(self):
        for gate in self.gates:gate.set()
        self.worker.stop_event.set()
        if self.worker.is_alive():self.worker.join(8)
        self.assertFalse(self.worker.is_alive())
        self.store.db.close()
        self.temp.cleanup()

    def gate(self):
        gate=threading.Event();self.gates.append(gate);return gate

    def test_platforms_have_independent_fifo_slots(self):
        ygate=self.gate();bgate=self.gate()
        ys,bs=threading.Event(),threading.Event();second=threading.Event()
        y1=self.store.add('https://youtu.be/aqz-KE-bpKQ',{})
        y2=self.store.add('https://youtu.be/jNQXAC9IVRw',{})
        b1=self.store.add('BV1Ss411o7Fb',{})
        order=[]
        def plan(child,t):
            site=platform_of(t.row['url'])
            def network():
                order.append(t.id)
                if t.id==y1:ys.set();ygate.wait(5)
                elif t.id==b1:bs.set();bgate.wait(5)
                else:second.set()
                self.store.result(t.id,'media',{'status':'ok'})
            yield Stage(site,'下载测试',network)
        with patch.object(Worker,'process_plan',plan):
            self.worker.start()
            self.assertTrue(ys.wait(3))
            self.assertTrue(bs.wait(3),'B站被YouTube全局队列挡住')
            self.assertFalse(second.is_set(),'同平台超出并发限制')
            deadline=time.monotonic()+2
            while self.worker.concurrency_status()['platforms']['youtube']['active']!=1 and time.monotonic()<deadline:
                threading.Event().wait(.01)
            status=self.worker.concurrency_status()
            self.assertEqual(status['platforms']['bili']['active'],1)
            self.assertEqual(status['platforms']['youtube']['active'],1)
            ygate.set()
            self.assertTrue(second.wait(3))
            self.assertLess(order.index(y1),order.index(y2))
            bgate.set();self.worker.stop_event.set();self.worker.join(5)

    def test_merge_does_not_occupy_download_slot_or_executor(self):
        local_gate=self.gate()
        local_started=threading.Event();second_download=threading.Event();third_download=threading.Event()
        ids=[self.store.add('BV1Ss411o7Fb',{}) for _ in range(3)]
        def plan(child,t):
            def network():
                if t.id==ids[1]:second_download.set()
                if t.id==ids[2]:third_download.set()
            def merge():
                if t.id==ids[0]:local_started.set();local_gate.wait(6)
                self.store.result(t.id,'media',{'status':'ok'})
            yield Stage('bili','下载',network)
            yield Stage('local','合并',merge)
        with patch.object(Worker,'process_plan',plan):
            self.worker.start()
            self.assertTrue(local_started.wait(3))
            self.assertTrue(second_download.wait(3),'合并时没有释放下载名额')
            self.assertTrue(third_download.wait(3),'等待本地队列的任务占住了下载线程')
            deadline=time.monotonic()+2
            while self.worker.concurrency_status()['local']['active']!=1 and time.monotonic()<deadline:
                threading.Event().wait(.01)
            snap=self.worker.concurrency_status()
            self.assertEqual(snap['local']['active'],1)
            self.assertLessEqual(snap['platforms']['bili']['active'],1)
            self.assertFalse(local_gate.is_set())
            local_gate.set();self.worker.stop_event.set();self.worker.join(5)

    def test_cancel_waiting_local_does_not_execute_local_work(self):
        gate=self.gate();blocked=threading.Event();merged=[]
        first=self.store.add('BV1Ss411o7Fb',{});second=self.store.add('BV1Ss411o7Fb',{})
        def plan(child,t):
            yield Stage('bili','下载',lambda:None)
            def local():
                if t.id==first:blocked.set();gate.wait(5)
                merged.append(t.id)
            yield Stage('local','合并',local)
        with patch.object(Worker,'process_plan',plan):
            self.worker.start();self.assertTrue(blocked.wait(3))
            deadline=time.monotonic()+3
            while self.store.get(second)['phase']!='waiting_local' and time.monotonic()<deadline:
                threading.Event().wait(.02)
            self.assertEqual(self.store.get(second)['phase'],'waiting_local')
            self.store.request_cancel(second)
            deadline=time.monotonic()+3
            while self.store.get(second)['status']!='cancelled' and time.monotonic()<deadline:
                threading.Event().wait(.02)
            self.assertEqual(self.store.get(second)['status'],'cancelled')
            gate.set();self.worker.stop_event.set();self.worker.join(5)
            self.assertNotIn(second,merged)

    def test_cancel_after_proxy_acquire_closes_generator_finally(self):
        cancelled=set();cleanup=[];completed=[]
        q=PipelineScheduler(self.settings,lambda tid:tid in cancelled,lambda *a:None,
                            lambda tid,error:completed.append((tid,error)),Cancelled)
        def plan():
            lease=yield Stage('youtube','代理占用',lambda:True)
            try:
                yield Stage('local','本地处理',lambda:None)
            finally:
                cleanup.append(lease)
        try:
            q.add(1,'youtube',plan());q.tick()
            for future in list(q.running):future.result(timeout=2)
            cancelled.add(1);q.tick()
            self.assertEqual(cleanup,[True])
            self.assertIsInstance(completed[0][1],Cancelled)
        finally:q.close()

    def test_retry_id_cannot_inherit_cancelled_queue_entry(self):
        cancelled=set();finished=[];calls=[]
        q=PipelineScheduler(self.settings,lambda tid:tid in cancelled,lambda *a:None,
                            lambda tid,error:finished.append(tid),Cancelled)
        def plan():yield Stage('local','处理',lambda:calls.append('executed'))
        try:
            q.add(1,'bili',plan());cancelled.add(1);q.tick()
            self.assertNotIn(1,q.queues['local'])
            cancelled.clear();q.add(1,'bili',plan());q.tick()
            for f in list(q.running):f.result(timeout=2)
            q.tick()
            self.assertEqual(calls,['executed'])
            self.assertEqual(finished,[1,1])
        finally:q.close()

    def test_folder_wait_does_not_hold_platform_slot(self):
        completed=[];finished=[]
        q=PipelineScheduler(self.settings,lambda _:False,lambda *a:None,
                            lambda tid,error:finished.append(tid),Cancelled)
        gate=self.gate()
        def plan(tid,path):
            yield ClaimFolder(path)
            yield Stage('bili','下载',lambda:completed.append(tid))
            if tid==1:yield Stage('local','合并',lambda:gate.wait(4))
        try:
            q.add(1,'bili',plan(1,'/same'));q.add(2,'bili',plan(2,'/same'));q.add(3,'bili',plan(3,'/other'))
            deadline=time.monotonic()+3
            while 3 not in completed and time.monotonic()<deadline:q.tick();threading.Event().wait(.01)
            self.assertIn(3,completed)
            self.assertNotIn(2,completed)
            gate.set()
            deadline=time.monotonic()+3
            while q.tasks and time.monotonic()<deadline:q.tick();threading.Event().wait(.01)
            self.assertIn(2,completed)
        finally:gate.set();q.close()


class MigrationTests(unittest.TestCase):
    def test_old_settings_migrate_per_platform_and_stay_independent(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);(path/'settings.json').write_text(json.dumps({'concurrency':3}))
            s=Settings(path,{'BA_DOWNLOAD_DIR':temp})
            self.assertEqual((s.get('concurrency_bili'),s.get('concurrency_youtube'),s.get('concurrency_local')),(3,3,1))
            s.update({'concurrency_bili':1,'concurrency_youtube':4,'concurrency_local':2})
            s=Settings(path,{'BA_DOWNLOAD_DIR':temp})
            self.assertEqual((s.get('concurrency_bili'),s.get('concurrency_youtube'),s.get('concurrency_local')),(1,4,2))

    def test_invalid_limits_do_not_change_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            s=Settings(temp,{'BA_DOWNLOAD_DIR':temp})
            for changes in ({'concurrency_bili':0},{'concurrency_youtube':5},{'concurrency_local':3}):
                with self.assertRaises(ValueError):s.update(changes)
            self.assertEqual((s.get('concurrency_bili'),s.get('concurrency_youtube'),s.get('concurrency_local')),(2,2,1))

    def test_old_database_adds_phase_columns_without_losing_tasks(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'t.sqlite'
            d=sqlite3.connect(path)
            d.execute("create table tasks(id integer primary key,url text,options text,status text,title text,bvid text,folder text,progress text,error text,results text,created real,started real,finished real)")
            d.execute("insert into tasks(id,url,options,status,results) values(1,'https://youtu.be/aqz-KE-bpKQ','{}','running','{}')")
            d.commit();d.close()
            store=Store(path)
            try:
                self.assertEqual(store.get(1)['platform'],'youtube')
                store.requeue_running();self.assertEqual(store.get(1)['phase'],'queued')
                self.assertIsNone(store.next_task('bili'))
                self.assertEqual(store.next_task('youtube')['id'],1)
            finally:store.db.close()
