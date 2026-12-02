from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock
from app.collections import Collections,CollectionError,Enumerator,collection_link
from app.store import Store


def rows(count=125):
    return [{'site':'bili','id':'BV'+str(i).zfill(10),'title':'合集视频 '+str(i),
             'url':'https://www.bilibili.com/video/BV'+str(i).zfill(10)+'/','author':'UP','duration':30}
            for i in range(count)]


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'tasks.sqlite')
        self.addCleanup(self.temp.cleanup);self.addCleanup(self.store.db.close)

    def service(self,enumerator= None):
        s=Collections(enumerator or (lambda source:iter(rows())))
        self.addCleanup(lambda:s.pool.shutdown(wait=True));return s

    def ready(self,s,url='https://space.bilibili.com/123'):
        key=s.start(url)['id'];s.pool.shutdown(wait=True);return key

    def test_url_shapes_and_host_validation(self):
        cases=[('https://space.bilibili.com/123','account'),('https://space.bilibili.com/123/upload/video','account'),
               ('https://space.bilibili.com/123/lists/456?type=season','season'),
               ('https://space.bilibili.com/123/channel/collectiondetail?sid=456','season'),
               ('https://space.bilibili.com/123/channel/seriesdetail?sid=456','series'),
               ('https://space.bilibili.com/123/channel/collectiondetail?sid=456&type=season','season'),
               ('https://www.bilibili.com/video/BV1Xa4y1W7PB','video_collection'),
               ('https://www.youtube.com/@GameMakersToolkit','account'),
               ('https://www.youtube.com/channel/UCabc/videos','account'),
               ('https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PLabc','playlist')]
        for url,kind in cases:self.assertEqual(collection_link(url)['kind'],kind)
        for url in ('https://evil.example/?list=abc','https://youtube.com:9000/@user','https://space.bilibili.com/123/favlist'):
            with self.assertRaises(CollectionError):collection_link(url)

    def test_listing_is_paged_and_creates_no_task_until_confirmation(self):
        s=self.service();key=self.ready(s)
        self.assertEqual(s.get(key)['total'],125);self.assertEqual(len(s.get(key)['entries']),50)
        self.assertEqual(s.get(key,3)['entries'][0]['index'],100)
        self.assertEqual(s.get(key,query='视频 124')['matched'],1)
        self.assertEqual(self.store.list(),[])
        ids=s.confirm(key,{'indices':[0,51,124]},{'items':['video']},self.store)
        self.assertEqual(len(ids),3);self.assertEqual(self.store.get(ids[-1])['options']['preview']['title'],'合集视频 124')
        self.assertNotIn('pages',self.store.get(ids[0])['options'])
        self.assertEqual(s.confirm(key,{'indices':[124,51,0]},{'items':['video']},self.store),ids)
        with self.assertRaises(CollectionError):s.confirm(key,{'all':True},{'items':['video']},self.store)

    def test_all_selection_spans_pages_and_excludes_only_chosen_ids(self):
        s=self.service();key=self.ready(s)
        ids=s.confirm(key,{'all':True,'excluded':[0,124]},{'items':['video','audio']},self.store)
        self.assertEqual(len(ids),123)
        self.assertEqual(self.store.get(ids[0])['options']['preview']['title'],'合集视频 1')
        self.assertEqual(self.store.get(ids[-1])['options']['preview']['title'],'合集视频 123')

    def test_partial_failure_keeps_entries_and_reports_incomplete(self):
        def enumerate(source):
            yield from rows(3)
            raise OSError('HTTP 412')
        s=self.service(enumerate);key=self.ready(s)
        self.assertEqual(s.get(key)['state'],'partial');self.assertIn('412',s.get(key)['error'])
        self.assertEqual(len(s.confirm(key,{'all':True},{'items':['video']},self.store)),3)

    def test_duplicate_sources_and_tampered_indices(self):
        s=self.service(lambda source:rows(3)+rows(3));key=self.ready(s)
        self.assertEqual(s.get(key)['total'],3)
        for selection in ({'indices':[999]},{'indices':[-1]},{'all':True,'excluded':[True]}):
            with self.assertRaises(CollectionError):s.confirm(key,selection,{},self.store)
        self.assertEqual(self.store.list(),[])

    def test_unavailable_items_are_listed_but_not_selected_by_all(self):
        source=rows(3);source[1].update(selectable=False,unavailable_reason='私有视频')
        s=self.service(lambda _:source);key=self.ready(s)
        result=s.get(key);self.assertEqual(result['total'],3);self.assertEqual(result['selectable_total'],2)
        with self.assertRaises(CollectionError):s.confirm(key,{'indices':[1]},{'items':['video']},self.store)
        self.assertEqual(len(s.confirm(key,{'all':True},{'items':['video']},self.store)),2)

    def test_stop_reading_closes_generator_and_never_enqueues(self):
        entered=threading.Event();release=threading.Event();closed=[]
        def enumerate(source):
            try:
                yield rows(1)[0];entered.set();release.wait(3);yield rows(2)[1]
            finally:closed.append(True)
        s=self.service(enumerate);key=s.start('https://space.bilibili.com/123')['id'];self.assertTrue(entered.wait(2))
        s.cancel(key);release.set();s.pool.shutdown(wait=True)
        self.assertEqual(s.get(key)['state'],'partial');self.assertEqual(s.get(key)['total'],1)
        self.assertEqual(closed,[True]);self.assertEqual(self.store.list(),[])

    def test_resume_deduplicates_and_does_not_expand_previous_all_selection(self):
        from concurrent.futures import ThreadPoolExecutor
        calls=[]
        def enumerate_rows(source):
            calls.append(dict(source))
            for i,row in enumerate(rows(4)):
                yield {**row,'source_page':i//2+1}
                if len(calls)==1 and i==1:raise OSError('412')
        s=self.service(enumerate_rows);key=self.ready(s)
        self.assertEqual(s.get(key)['total'],2)
        s.pool=ThreadPoolExecutor(max_workers=1);s.resume(key);s.pool.shutdown(wait=True)
        self.assertEqual(calls[1]['_resume_page'],1)
        self.assertEqual(s.get(key)['total'],4);self.assertEqual(s.get(key)['state'],'ready')
        ids=s.confirm(key,{'all':True,'through':2,'indices':[3],'excluded':[0]},{'items':['video']},self.store)
        self.assertEqual([self.store.get(i)['options']['preview']['title'] for i in ids],['合集视频 1','合集视频 3'])

    def test_bili_all_pages_are_read_without_per_video_playurl_calls(self):
        client=Mock();client.fork.return_value=client
        client.get.side_effect=[{'archives':[{'bvid':'BV1Ss411o7Fb','title':'first'}],'page':{'total':2}},
                                {'archives':[{'bvid':'BV1Xa4y1W7PB','title':'second'}],'page':{'total':2}}]
        result=list(Enumerator(client,None)({'site':'bili','kind':'season','mid':'123','id':'456'}))
        self.assertEqual(len(result),2);self.assertEqual(client.get.call_args.args[1]['page_num'],2)
        client.playurl.assert_not_called()
