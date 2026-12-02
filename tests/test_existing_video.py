from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import unittest

from app.duplicates import VideoSubmissions
from app.store import Store
from app.prepared_preview import available
from app.prepare_preview import prepare


class ExistingTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.store=Store(self.root/'tasks.db');self.addCleanup(self.store.db.close)
        self.files={};self.pages=None
        self.submit=VideoSubmissions(self.store,lambda r:self.files.get(r['id'],[]),lambda _:self.pages)
        self.bv='BV1z34y1f7bW';self.url='https://www.bilibili.com/video/'+self.bv+'/'
        self.opts={'items':['video']}

    def done(self,p):
        tid=self.store.add(self.url+'?p='+str(p),self.opts)
        self.store.update(tid,bvid=self.bv,title='同名',status='done',folder='/archive')
        name=f'P{p:03}_标题/video.mp4'
        self.files[tid]=[{'name':name,'path':'/archive/'+name,'size':888}]
        return tid

    def test_three_records_one_path_points_to_oldest_surviving_file(self):
        a,b,c=[self.done(1) for _ in range(3)]
        result=self.submit.add_many([(self.url+'?p=1',self.opts)])
        self.assertEqual(result['ids'],[a]);self.assertEqual(result['created_ids'],[])
        self.assertEqual(result['duplicates'][0]['path'],'/archive/P001_标题/video.mp4')
        self.assertEqual(self.store.page()['all_total'],3)
        self.files[a]=[];self.assertEqual(self.submit.add_many([(self.url+'?p=1',self.opts)])['ids'],[b])

    def test_mixed_pages_and_disjoint_files(self):
        p2=self.done(2);p1=self.done(1)
        result=self.submit.add_many([(self.bv,{**self.opts,'pages':[1,2,3]})]);tid=result['created_ids'][0]
        self.assertEqual(self.store.get(tid)['options']['pages'],[3]);self.assertEqual({h['id'] for h in result['duplicates']},{p1,p2})
        self.assertEqual(self.submit.add_many([(self.bv,{**self.opts,'pages':[1,2,3]})])['created_ids'],[])

    def test_missing_or_different_video_is_not_suppressed(self):
        a=self.done(1);self.files[a]=[]
        self.assertEqual(len(self.submit.add_many([(self.url+'?p=1',self.opts)])['created_ids']),1)
        self.assertEqual(len(self.submit.add_many([('BV1Ss411o7Fb',self.opts)])['created_ids']),1)

    def test_duplicate_in_concurrent_and_single_batch_submits(self):
        urls=['https://youtu.be/aqz-KE-bpKQ','https://www.youtube.com/watch?v=aqz-KE-bpKQ']
        with ThreadPoolExecutor(4) as pool:
            replies=list(pool.map(lambda _:self.submit.add_many([(x,self.opts) for x in urls]),range(4)))
        self.assertEqual(sum(len(r['created_ids']) for r in replies),1)
        self.assertEqual(self.store.page()['all_total'],1)
        self.assertTrue(all(r['ids']==[1] for r in replies))

    def test_unknown_full_page_request_excludes_only_present_parts(self):
        self.done(1);r=self.submit.add_many([(self.bv,self.opts)])
        self.assertEqual(self.store.get(r['created_ids'][0])['options']['exclude_pages'],[1])
        again=self.submit.add_many([(self.bv,self.opts)])
        self.assertEqual(again['created_ids'],[])
        self.assertEqual(self.store.page()['all_total'],2)

    def test_audio_only_record_is_not_video_evidence(self):
        tid=self.done(1)
        self.store.update(tid, options='{"items":["audio"]}')
        self.assertEqual(len(self.submit.add_many([(self.url+'?p=1',self.opts)])['created_ids']),1)

    def test_prepared_copy_is_reused_and_invalidates_with_source(self):
        source=self.root/'source.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=160x120:r=15','-t','1',
                        '-threads','1','-c:v','libx264',str(source)],check=True)
        target=prepare(source);self.assertEqual(available(source),target)
        st=target.stat();self.assertEqual(prepare(source).stat().st_mtime_ns,st.st_mtime_ns)
        with source.open('ab') as out:out.write(b'x')
        self.assertIsNone(available(source))
