import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.archives import Archives
from app.collections import CollectionError, Enumerator, collection_link
from app.duplicates import VideoSubmissions
from app.reading import bounded_read, paragraphs, read_task
from app.store import Store


def entry(n):
    return {'site':'bili','id':f'BV{n:010d}','title':f'归档 {n}','selectable':True}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'tasks.sqlite';self.store=Store(self.path)
        self.addCleanup(self.store.db.close)
        self.rows=[entry(1),entry(2)]
        self.submissions=VideoSubmissions(self.store,lambda _:[],lambda _:None)
        self.lib=Archives(self.store,lambda _:iter(self.rows),self.submissions,clock=lambda:1000)
        self.options={'url':'https://space.bilibili.com/123/video','title':'来源','items':['video','meta']}

    def create(self,mode='manual'):
        sid=self.lib.save(dict(self.options,mode=mode))['id'];self.assertTrue(self.lib.scan_once());return sid

    def test_baseline_then_auto_and_persisted_receipt(self):
        sid=self.create('auto');self.assertEqual(self.store.list(),[])
        self.rows.append(entry(3));self.lib.request(sid);self.lib.scan_once()
        task=self.store.list()[0]
        self.assertEqual(task['options']['preview']['id'],entry(3)['id']);self.assertFalse(task['options']['allow_lower'])
        other=Store(self.path);self.addCleanup(other.db.close)
        archive=Archives(other,lambda _:iter(self.rows),VideoSubmissions(other,lambda _:[],lambda _:None))
        self.assertEqual(archive.submit(sid,[entry(3)['id']])['created'],0)
        self.assertEqual(archive.get(sid)['counts']['pending'],2)

    def test_notify_is_not_download_and_alias_is_unique(self):
        sid=self.create('notify');self.rows.append(entry(3));self.lib.request(sid);self.lib.scan_once()
        self.assertEqual(self.lib.get(sid,view='new')['counts']['new'],1);self.assertEqual(self.store.list(),[])
        with self.assertRaisesRegex(CollectionError,'已保存'):
            self.lib.save(dict(self.options,url='https://space.bilibili.com/123/?tracking=ignored'))

    def test_periodic_scan_yields_to_download_work(self):
        now=[1000]
        self.lib.clock=lambda:now[0]
        sid=self.create('notify');self.rows.append(entry(3));now[0]+=21601
        self.lib.idle=lambda:False
        self.assertFalse(self.lib.scan_once());self.assertEqual(self.lib.get(sid)['counts']['pending'],2)
        self.lib.idle=lambda:True
        self.assertTrue(self.lib.scan_once());self.assertEqual(self.lib.get(sid)['counts']['new'],1)

    def test_auto_submission_failure_is_retried_without_rediscovery(self):
        sid=self.create('auto');self.rows.append(entry(3));self.lib.request(sid)
        with patch.object(self.submissions,'check',side_effect=OSError('fixture')):self.lib.scan_once()
        self.assertIn('自动入队未完成',self.lib.get(sid)['source']['error'])
        self.assertEqual(self.store.list(),[])
        self.lib.request(sid);self.lib.scan_once()
        self.assertEqual(len(self.store.list()),1)

    def test_submission_and_receipt_roll_back_together(self):
        sid=self.create()
        with self.store.lock,self.store.db as db:
            db.execute("create trigger abort_receipt before insert on archive_jobs begin select raise(abort,'fixture'); end")
        with self.assertRaisesRegex(CollectionError,'未保存'):self.lib.submit(sid,[entry(1)['id']])
        self.assertEqual(self.store.list(),[]);self.assertEqual(self.lib.get(sid)['counts']['pending'],2)
        with self.store.lock,self.store.db as db:db.execute('drop trigger abort_receipt')
        self.assertEqual(self.lib.submit(sid,[entry(1)['id']])['created'],1)

    def test_existing_retry_and_remove_do_not_delete_tasks(self):
        tid=self.store.add('https://www.bilibili.com/video/BV0000000001/',{'items':['video']})
        sid=self.create();result=self.lib.submit(sid,[entry(1)['id']]);self.assertEqual(result,{'count':1,'created':0})
        self.store.update(tid,status='failed');self.assertEqual(self.lib.get(sid)['retryable'],1)
        self.assertEqual(self.lib.retry(sid)['count'],1);self.assertEqual(self.store.get(tid)['status'],'queued')
        self.lib.delete(sid);self.assertEqual(self.lib.list(),[]);self.assertIsNotNone(self.store.get(tid))

    def test_partial_baseline_and_limits_never_auto_enqueue(self):
        original=self.lib.enumerate_source
        def partial(_):
            yield entry(1)
            raise OSError('test unavailable')
        self.lib.enumerate_source=partial;sid=self.create('auto')
        self.assertEqual(self.lib.get(sid)['source']['initialized'],0)
        self.lib.enumerate_source=original;self.lib.request(sid);self.lib.scan_once()
        self.assertEqual(self.lib.get(sid)['source']['initialized'],1)
        self.rows.append(entry(3));self.lib.request(sid)
        with patch('app.archives.MAX_ENTRIES',2):self.lib.scan_once()
        self.assertTrue(self.lib.get(sid)['source']['limited']);self.assertEqual(self.store.list(),[])

    def test_invalid_source_and_no_external_media_url(self):
        with self.assertRaises(CollectionError):self.lib.save(dict(self.options,url='https://www.bilibili.com/watchlater/'))
        self.rows=[dict(entry(1),url='https://example.invalid')]
        sid=self.create();self.lib.submit(sid,[entry(1)['id']]);self.assertIn('www.bilibili.com',self.store.list()[0]['url'])

    def test_phase_trace_bounded_and_legacy_progress_preserved(self):
        tid=self.store.add('BV0000000001',{})
        import json
        for i in range(30):self.store.record_phase(tid,'processing',f'阶段 {i}')
        row=self.store.get(tid);self.assertEqual(row['progress'],'阶段 29');self.assertEqual(len(json.loads(row['phase_trace'])),18)


class PersonalCollectionsTests(unittest.TestCase):
    def test_links(self):
        for url in ('https://space.bilibili.com/123/favlist?fid=456','https://www.bilibili.com/list/ml456'):
            self.assertEqual(collection_link(url)['id'],'456')
        self.assertEqual(collection_link('https://www.bilibili.com/watchlater/#/list')['kind'],'watch_later')
        with self.assertRaises(CollectionError):collection_link('https://space.bilibili.com/123/favlist')

    def test_favorite_paging_and_unavailable_kept(self):
        c=Mock();c.get.side_effect=[{'has_more':True,'medias':[{'bvid':'BV0000000001','title':'收藏'}]},
                                    {'has_more':False,'medias':[{'bvid':'BV0000000002','title':'已失效视频'}]}]
        with patch('app.collections.time.sleep'):
            rows=list(Enumerator(None,None).bili_saved(c,{'id':'3'},'favorite',1))
        self.assertEqual([r['source_page'] for r in rows],[1,2]);self.assertFalse(rows[1]['selectable']);self.assertEqual(rows[1]['url'],'')

    def test_watch_later_requires_login_and_signs_only_platform_request(self):
        c=Mock();c.nav.return_value={'login':False};e=Enumerator(None,None)
        with self.assertRaisesRegex(CollectionError,'扫码'):list(e.bili_saved(c,{},'watch_later',1))
        c.get.assert_not_called();c.nav.return_value={'login':True};c.sign.side_effect=lambda args:args
        c.get.return_value={'count':1,'list':[{'bvid':'BV0000000001','title':'稍后看'}]}
        self.assertEqual(len(list(e.bili_saved(c,{},'watch_later',1))),1)
        self.assertEqual(c.get.call_args.args[1]['viewed'],0)


class ReadingTests(unittest.TestCase):
    def test_vtt_rolling_and_independent_repetitions(self):
        text='WEBVTT\n\n00:01.000 --> 00:02.000\n<c>第一句</c>\n\n00:01.900 --> 00:03.000\n第一句\n第二句\n\n00:10.000 --> 00:11.000\n第二句\n'
        self.assertEqual([(r['start'],r['text']) for r in paragraphs(text)],[(1,'第一句 第二句'),(10,'第二句')])

    def test_file_read_cap_and_part_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'zh.srt';p.write_text('1\n00:00:10,000 --> 00:00:11,000\n文本')
            with self.assertRaises(ValueError):bounded_read(p,3)
            f={'name':'P002_第二段/subtitles/zh.srt','kind':'subtitle','path':str(p)}
            video={'name':'P002_第二段/clip.mp4','path':'/download/P002/clip.mp4'}
            res=read_task([f],[video],f['name']);self.assertEqual(res['selected']['video'],video['path']);self.assertEqual(res['paragraphs'][0]['start'],10)
            with self.assertRaises(ValueError):read_task([f],[video],'../outside.srt')
            self.assertIsNone(read_task([f],[])['tracks'][0]['video'])
