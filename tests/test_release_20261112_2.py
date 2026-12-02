import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from app.bili import BiliError, Client
from app.events import Events
from app.media_info import frame_rate, subtitle_summary, write_media_info
from app.preview import Previews, PreviewError, Resolver, source_link
from app.settings import Settings, SettingsError
from app.store import Store
from app.updater import Updater
from app.worker import Worker, Task, Cancelled
from app.yt_task import _with_refresh
from app.youtube import YouTube


def entry(text='BV1Ss411o7Fb'):
    return {'site':'bili','id':'BV1Ss411o7Fb','url':'https://www.bilibili.com/video/BV1Ss411o7Fb/',
            'title':'真正的视频标题','author':'作者','duration':42,'thumbnail':'','description':'简介',
            'published':0,'quality':None,'warnings':[],'subtitles':{'state':'none','tracks':[]},
            'pages':[{'page':1,'title':'第一集'},{'page':2,'title':'第二集'}],
            'selected_pages':[1,2],'quality_page':1}


class PreviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/'t.sqlite')
        self.clock=[1000.0]
        self.service=Previews(entry,clock=lambda:self.clock[0])

    def tearDown(self):
        self.service.pool.shutdown(wait=True)
        self.store.db.close()
        self.tmp.cleanup()

    def ready(self):
        key=self.service.start('BV1Ss411o7Fb')['id']
        self.service.pool.shutdown(wait=True)
        return key

    def test_preview_never_creates_task_and_confirm_is_idempotent(self):
        key=self.ready()
        self.assertEqual(self.store.list(),[])
        self.assertEqual(self.service.get(key)['entries'][0]['title'],'真正的视频标题')
        opts={'items':['video','subtitle']}
        ids=self.service.confirm(key,[{'index':0,'pages':[2]}],opts,self.store)
        self.assertEqual(ids,self.service.confirm(key,[{'index':0,'pages':[2]}],opts,self.store))
        task=self.store.get(ids[0])
        self.assertEqual(task['options']['pages'],[2])
        self.assertEqual(task['title'],'真正的视频标题')
        self.assertEqual(len(self.store.list()),1)
        with self.assertRaises(PreviewError):
            self.service.confirm(key,[{'index':0,'pages':[1]}],opts,self.store)

    def test_bad_pages_expiry_and_client_tampering_rejected(self):
        key=self.ready()
        payload=self.service.get(key)
        payload['entries'][0]['url']='https://evil.example/'
        for selection in ([{'index':4,'pages':[1]}],[{'index':0,'pages':[]}],[{'index':0,'pages':[99]}]):
            with self.assertRaises(PreviewError):self.service.confirm(key,selection,{},self.store)
        self.assertEqual(self.store.list(),[])
        self.clock[0]+=1000
        with self.assertRaises(PreviewError):self.service.confirm(key,[{'index':0,'pages':[1]}],{},self.store)

    def test_background_queue_survives_ttl_without_polling_until_ready(self):
        entered,release=threading.Event(),threading.Event()
        def slow(text):
            entered.set()
            if not release.wait(3):raise RuntimeError('test gate timed out')
            return entry(text)
        self.service.resolver=slow
        first=self.service.start('BV1Ss411o7Fb')['id']
        try:
            self.assertTrue(entered.wait(1))
            self.clock[0]+=1000
            second=self.service.start('BV1GJ411x7h7')['id']
            self.assertEqual(self.service.get(first)['state'],'loading')
            self.assertEqual(self.service.get(second)['state'],'loading')
            self.assertEqual(self.store.list(),[])
        finally:release.set()
        self.service.pool.shutdown(wait=True)
        for key in (first,second):
            self.assertEqual(self.service.get(key)['state'],'ready')
            self.assertEqual(len(self.service.get(key)['entries']),1)
        self.clock[0]+=901
        with self.assertRaises(PreviewError):self.service.get(first)

    def test_no_unknown_host_or_wrong_url_extracted(self):
        for text in ['https://evil.example/BV1Ss411o7Fb','https://notyoutube.com/watch?v=aqz-KE-bpKQ',
                     'https://www.youtube.com/playlist?list=abc','https://b23.tv:123/x',
                     'https://www.bilibili.com/video/BV1Ss411o7Fb/?p=0']:
            with self.assertRaises(PreviewError):source_link(text)
        self.assertEqual(source_link('https://youtu.be/aqz-KE-bpKQ?t=4'),
                         ('youtube','https://www.youtube.com/watch?v=aqz-KE-bpKQ'))
        self.assertEqual(source_link('看看这个 https://www.bilibili.com/video/BV1Ss411o7Fb/?p=2&foo=x')[1],
                         'https://www.bilibili.com/video/BV1Ss411o7Fb/?p=2')

    def test_youtube_preview_releases_proxy_on_parse_failure(self):
        yt=Mock();yt.resolve.return_value=({'_type':'playlist'},False,'proxy')
        with self.assertRaises(PreviewError):Resolver(Mock(),yt,{}).youtube_preview('url')
        yt.ninja.release.assert_called_once()

    def test_preview_reports_ninja_auth_error_and_explains_tls_error(self):
        from app.ninja import NinjaError
        for error,expected in ((NinjaError('Ninja 令牌无效或已过期，请更新 BA_NINJA_TOKEN'),'Ninja 令牌无效'),
                               (BiliError('SSL: UNEXPECTED_EOF_WHILE_READING'),'连接视频平台时被提前断开')):
            service=Previews(Mock(side_effect=error))
            key=service.start('https://x.com/user/status/123/video/1')['id']
            service.pool.shutdown(wait=True)
            row=service.get(key)['entries'][0]
            self.assertEqual(row['status'],'failed');self.assertIn(expected,row['error'])
            self.assertEqual(self.store.list(),[])


class MediaInfoTest(unittest.TestCase):
    def test_subtitles_do_not_claim_old_files_as_new_success(self):
        from app.yt_task import _subs
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'subtitles').mkdir()
            (root/'subtitles/sub.en.srt').write_text('old subtitle')
            worker=Mock();worker.youtube.download.return_value=None
            worker.local.side_effect=lambda task,fn,label:fn()
            result=_subs(worker,Mock(),{'subtitles':{'en':[{}]}},root,'',False,True,False)
            self.assertEqual(result['_status'],'failed')
            self.assertEqual(result['tracks'],[])

    def test_states_are_not_misreported_as_no_subtitles(self):
        self.assertEqual(subtitle_summary(False,{'status':'ok'})['state'],'not_requested')
        self.assertEqual(subtitle_summary(True,{'status':'failed'})['state'],'failed')
        self.assertEqual(subtitle_summary(True,{'status':'none'})['state'],'none')
        self.assertEqual(subtitle_summary(True,{'status':'ok','note':'旧记录'})['state'],'unknown')
        track={'language':'zh-CN','kind':'manual','file':'subtitles/zh-CN.srt'}
        self.assertEqual(subtitle_summary(True,{'status':'ok','tracks':[track]})['state'],'saved')

    def test_sidecar_has_actual_media_fields_and_sidecar_subtitles(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'video.mp4').write_bytes(b'fixture')
            summary=write_media_info(p,{'file':'video.mp4','width':1920,'height':1080,'fps':'60000/1001',
                                      'codec':'h264','audio_codec':'aac','has_audio':True,
                                      'embedded_subtitles':0},False)
            info=json.loads((p/'media-info.json').read_text())
            self.assertEqual(info['codec_name'],'H.264 / AVC')
            self.assertEqual(info['fps'],59.94)
            self.assertEqual(info['embedded_subtitles'],0)
            self.assertEqual(summary['state'],'not_requested')
            self.assertIn('未选择下载字幕',(p/'media-info.txt').read_text())
        self.assertIsNone(frame_rate('0/0'))


class RetryTest(unittest.TestCase):
    def test_concurrent_cookie_sessions_do_not_overwrite_uploaded_file(self):
        with tempfile.TemporaryDirectory() as d:
            yt=YouTube(d,Mock(),{})
            text='# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tfixture-only\n'
            yt.save_cookies(text)
            with yt.session_cookies({},True) as one,yt.session_cookies({},True) as two:
                p1,p2=Path(one['cookiefile']),Path(two['cookiefile'])
                self.assertNotEqual(p1,p2)
                p1.write_text('changed by yt-dlp')
                self.assertEqual(p2.read_text(),text)
                self.assertEqual(yt.cookie_file.read_text(),text)
            self.assertFalse(p1.exists())
            self.assertFalse(p2.exists())

    def test_403_refresh_uses_new_urls_cookie_mode_and_same_proxy(self):
        worker=Mock();worker.youtube.has_cookies.return_value=True
        worker.youtube.extract.return_value={'webpage_url':'url','new':True}
        attempts=[]
        def download(info,cookies):
            attempts.append((info,cookies))
            if len(attempts)==1:raise BiliError('HTTP Error 403: Forbidden')
            return 'saved'
        with patch('time.sleep'):
            result=_with_refresh(worker,Mock(),{'webpage_url':'url'},download,'same-proxy',False)
        self.assertEqual(result,'saved')
        self.assertTrue(attempts[-1][1])
        worker.youtube.extract.assert_called_once_with('url','same-proxy',unittest.mock.ANY,use_cookies=True)
        worker.youtube.ninja.acquire.assert_not_called()
        worker.youtube.ninja.release.assert_not_called()

    def test_403_exhaustion_notifies_and_does_not_claim_success(self):
        w=Mock();w.youtube.has_cookies.return_value=False
        w.youtube.extract.return_value={'webpage_url':'url'}
        action=Mock(side_effect=BiliError('HTTP Error 403: Forbidden'))
        with patch('time.sleep'),self.assertRaises(BiliError) as ctx:
            _with_refresh(w,Mock(),{'webpage_url':'url'},action,'proxy',False)
        self.assertIn('已重新解析并重试',str(ctx.exception))
        self.assertEqual(action.call_count,3)
        w.events.raise_.assert_called_once()
        # The retry path still asks the updater to classify the error; the
        # updater itself must ignore generic 403 (covered below).
        w.updater.maybe_stale.assert_called_once()

    def test_extractor_error_reaches_kernel_update_classifier(self):
        w=Mock();w.youtube.has_cookies.return_value=False
        w.youtube.extract.return_value={'webpage_url':'url'}
        action=Mock(side_effect=BiliError('HTTP Error 503: Signature solving failed: nsig'))
        with patch('time.sleep'),self.assertRaises(BiliError):
            _with_refresh(w,Mock(),{'webpage_url':'url'},action,'proxy',False)
        w.updater.maybe_stale.assert_called_once()

    def test_cancellation_not_retried(self):
        w=Mock();action=Mock(side_effect=Cancelled())
        with self.assertRaises(Cancelled):_with_refresh(w,Mock(),{},action,'proxy',False)
        self.assertEqual(action.call_count,1)
        w.youtube.extract.assert_not_called()


class UpdaterStaleHintTest(unittest.TestCase):
    def test_generic_403_does_not_start_kernel_update_check(self):
        updater = Updater(Path(tempfile.mkdtemp()), Mock(), Mock())
        with patch('app.updater.threading.Thread') as thread:
            self.assertFalse(updater.maybe_stale('HTTP Error 403: Forbidden'))
        thread.assert_not_called()

    def test_signature_error_starts_kernel_update_check(self):
        updater = Updater(Path(tempfile.mkdtemp()), Mock(), Mock())
        with patch('app.updater.threading.Thread') as thread:
            self.assertTrue(updater.maybe_stale('Signature solving failed: nsig'))
        thread.assert_called_once()


class ConcurrentTest(unittest.TestCase):
    def test_failed_retry_preserves_successful_resources(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'t.sqlite')
            tid=store.add('BV',{'items':['video','cover']})
            store.next_task()
            store.result(tid,'cover',{'status':'ok'})
            store.result(tid,'media',{'status':'failed','note':'403'})
            store.finish(tid,'partial')
            self.assertTrue(store.requeue(tid))
            row=store.next_task()
            self.assertEqual(store.get(tid)['results']['cover']['status'],'ok')
            w=Worker(store,Mock(),Path(d),{})
            fn=Mock();t=Task(store,row)
            w.step(t,Mock(),'cover',fn)
            fn.assert_not_called()
            store.db.close()
    def test_worker_login_snapshot_error_cannot_leave_task_running(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'t.sqlite');client=Mock()
            client.fork.side_effect=RuntimeError('snapshot failed')
            worker=Worker(store,client,Path(d),{})
            tid=store.add('BV',{})
            worker.execute_task(store.next_task())
            self.assertEqual(store.get(tid)['status'],'failed')
            store.db.close()

    def test_two_tasks_really_overlap_then_limit_change(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'t.sqlite'); settings={'concurrency':2}
            worker=Worker(store,Mock(),Path(d),settings,events=Events(None))
            ids=[store.add('BV',{'items':['meta']}) for _ in range(3)]
            gate=threading.Event();both=threading.Event();third=threading.Event()
            seen=[];lock=threading.Lock()
            def work(child,t):
                from app.scheduler import Stage
                def download():
                    with lock:
                        seen.append(t.id)
                        if len(seen)==2:both.set()
                        if len(seen)==3:third.set()
                    if t.id in ids[:2]:gate.wait(5)
                    store.result(t.id,'meta',{'status':'ok'})
                yield Stage('bili','下载',download)
            with patch.object(Worker,'process_plan',work):
                worker.start()
                self.assertTrue(both.wait(4),'two tasks never overlapped')
                self.assertFalse(third.is_set())
                self.assertIn(store.get(ids[2])['phase'],('preparing','waiting_download'))
                settings['concurrency']=1
                gate.set()
                self.assertTrue(third.wait(4))
                deadline=time.monotonic()+2
                while not all(store.get(i)['status']=='done' for i in ids) and time.monotonic()<deadline:
                    threading.Event().wait(.02)
                worker.stop_event.set();worker.join(5)
            self.assertEqual(sorted(seen),ids)
            self.assertTrue(all(store.get(i)['status']=='done' for i in ids))
            store.db.close()

    def test_duplicate_output_directory_waits_until_released(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'t.sqlite');w=Worker(store,Mock(),Path(d),{})
            t1=Task(store,store.get(store.add('BV',{})));t1.folder_claim=None
            t2=Task(store,store.get(store.add('BV',{})));t2.folder_claim=None
            values={'up':'U','uid':'1','title':'T','id':'V'}
            w.make_folder(t1,'bili',values)
            finished=threading.Event()
            th=threading.Thread(target=lambda:(w.make_folder(t2,'bili',values),finished.set()))
            th.start()
            self.assertFalse(finished.wait(.1))
            with w._folder_condition:
                w._active_folders.discard(t1.folder_claim);w._folder_condition.notify_all()
            self.assertTrue(finished.wait(2));th.join()
            store.db.close()

    def test_limits_validated(self):
        with tempfile.TemporaryDirectory() as d:
            s=Settings(d,{'BA_DOWNLOAD_DIR':d})
            self.assertEqual(s.get('concurrency'),2)
            s.update({'concurrency':4})
            self.assertEqual(Settings(d,{'BA_DOWNLOAD_DIR':d}).get('concurrency'),4)
            for bad in (0,5,'x'):
                with self.assertRaises(SettingsError):s.update({'concurrency':bad})


if __name__=='__main__':unittest.main()
