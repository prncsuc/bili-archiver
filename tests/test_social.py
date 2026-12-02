from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from app.bili import BiliError
from app.platforms import platform_of
from app.preview import source_link,PreviewError
from app.social import Social,preview
from app.youtube import YouTube,LoginRequired
from app.scheduler import PLATFORMS,limits


class SocialTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.ninja=Mock();self.ninja.configured=True;self.ninja.acquire.return_value='http://proxy'

    def tearDown(self):self.tmp.cleanup()

    def test_public_links_and_share_text_normalize_without_unknown_hosts(self):
        for text,site in [('看这个 https://x.com/user/status/123/video/1?x=y','twitter'),
                          ('https://twitter.com/user/status/123','twitter'),
                          ('https://www.tiktok.com/@user/video/123','tiktok'),
                          ('https://vm.tiktok.com/ABC/','tiktok'),
                          ('https://v.douyin.com/abc/','douyin'),
                          ('https://www.iesdouyin.com/share/video/123/','douyin')]:
            self.assertEqual(source_link(text)[0],site);self.assertEqual(platform_of(text),site)
        for url in ('https://x.com/user','https://evil.com/https://x.com/user/status/123',
                    'https://www.tiktok.com/@user/live','https://www.douyin.com/note/123',
                    'https://x.com:9000/user/status/123'):
            with self.assertRaises(PreviewError):source_link(url)

    def test_cookies_are_scoped_to_the_exact_platform(self):
        adapter=Social('twitter',self.root,self.ninja,{})
        adapter.save_cookies('# Netscape HTTP Cookie File\n.x.com\tTRUE\t/\tTRUE\t0\tauth_token\tfixture\n'
                             '.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tunrelated\n')
        text=adapter.cookie_file.read_text();self.assertIn('fixture',text);self.assertNotIn('unrelated',text)
        self.assertEqual(adapter.cookie_file.stat().st_mode&0o777,0o600)
        with self.assertRaises(BiliError):Social('douyin',self.root,self.ninja,{}).save_cookies(text)
        with adapter.session_cookies({},True) as opts:
            self.assertNotEqual(opts['cookiefile'],str(adapter.cookie_file))
        self.assertFalse(Path(opts['cookiefile']).exists())

    def test_direct_first_and_network_fallback_releases_on_failure(self):
        adapter=Social('twitter',self.root,self.ninja,{})
        adapter.extract=Mock(side_effect=[BiliError('connection reset'),{'id':'1'}])
        info,used,proxy=adapter.resolve('https://x.com/user/status/1',lambda m:None)
        self.assertTrue(info['_ba_proxy_lease']);self.assertEqual(proxy,'http://proxy')
        adapter.extract=Mock(side_effect=[BiliError('connection reset'),BiliError('HTTP 403')])
        with self.assertRaises(BiliError):adapter.resolve('url',lambda m:None)
        self.ninja.release.assert_called_once()
        self.ninja.reset_mock();adapter.extract=Mock(side_effect=LoginRequired('fresh cookies'))
        with self.assertRaises(LoginRequired):adapter.resolve('url',lambda m:None)
        self.ninja.acquire.assert_not_called()

    def test_douyin_does_not_acquire_overseas_proxy(self):
        adapter=Social('douyin',self.root,self.ninja,{})
        adapter.extract=Mock(side_effect=BiliError('connection timeout'))
        with self.assertRaises(BiliError):adapter.resolve('url',lambda m:None)
        self.ninja.acquire.assert_not_called()

    def test_multiple_videos_are_not_silently_truncated(self):
        adapter=Social('twitter',self.root,self.ninja,{})
        with patch.object(YouTube,'extract',return_value={'_type':'playlist','entries':[{'id':'1'},{'id':'2'}]}):
            with self.assertRaisesRegex(BiliError,'多个视频'):adapter.extract('https://x.com/u/status/1','',lambda m:None)

    def test_x_proxy_tls_disconnect_retries_once_with_same_cookie_mode(self):
        adapter=Social('twitter',self.root,self.ninja,{})
        info={'id':'123','formats':[{'format_id':'v','width':128,'height':72,'vcodec':'h264','acodec':'aac'}]}
        with patch.object(YouTube,'extract',side_effect=[BiliError('SSL: UNEXPECTED_EOF_WHILE_READING'),info]) as extract,patch('app.social.time.sleep'):
            result=adapter.extract('https://x.com/u/status/1/video/1','http://proxy',lambda _:None,True)
        self.assertEqual(result['id'],'123');self.assertEqual(extract.call_count,2)
        self.assertEqual(extract.call_args_list[0],extract.call_args_list[1])
        self.ninja.acquire.assert_not_called()

    def test_x_tls_retry_is_bounded_and_login_error_not_retried(self):
        adapter=Social('twitter',self.root,self.ninja,{})
        for error,count in ((BiliError('Connection reset by peer'),2),(LoginRequired('Sign in'),1)):
            with patch.object(YouTube,'extract',side_effect=error) as extract,patch('app.social.time.sleep'):
                with self.assertRaises(BiliError):adapter.extract('https://x.com/u/status/1','http://proxy',lambda _:None,True)
            self.assertEqual(extract.call_count,count)

    def test_five_lanes_have_separate_limits(self):
        caps=limits({'concurrency_bili':2,'concurrency_youtube':3,'concurrency_twitter':4})
        self.assertEqual(caps['twitter'],4);self.assertEqual(caps['tiktok'],1);self.assertEqual(caps['douyin'],1)
        self.assertEqual(len(PLATFORMS),5)

    def test_tiktok_dimensions_come_from_media_header_not_fixed_540_mapping(self):
        from types import SimpleNamespace
        from contextlib import contextmanager
        import json
        adapter=Social('tiktok',self.root,self.ninja,{})
        info={'formats':[{'format_id':'h264_540p_800000-0','width':576,'height':1024,'url':'https://cdn.example/video'},
                         {'format_id':'h264_540p_800000-1','width':576,'height':1024,'url':'https://cdn.example/backup'}]}
        with patch.object(adapter,'media_header',return_value=b'fixture MP4 header') as header,patch('app.social.subprocess.run') as probe:
            probe.return_value=SimpleNamespace(returncode=0,stdout=json.dumps({'streams':[{'codec_type':'video','width':540,'height':960}]}))
            adapter.verify_tiktok_dimensions(info,'http://proxy',lambda _:None,False)
            self.assertEqual(header.call_count,1)
        for f in info['formats']:
            self.assertEqual((f['width'],f['height']),(540,960))
            self.assertEqual(f['_ba_dimensions_raw'],[576,1024])

    def test_social_metadata_success_then_cdn_failure_acquires_proxy(self):
        from app.social import social_plan
        from app.worker import Worker,Task
        from app.store import Store
        from app.scheduler import LocalWork,run_inline
        from app.events import Events
        store=Store(self.root/'tasks.sqlite');self.addCleanup(store.db.close)
        client=Social('twitter',self.root,self.ninja,{})
        info={'id':'123','title':'clip','webpage_url':'https://x.com/u/status/123','_ba_site':'twitter',
              'formats':[{'format_id':'v','width':128,'height':72,'fps':30,'vcodec':'h264','acodec':'aac'}]}
        client.resolve=Mock(return_value=(dict(info),False,''));client.extract=Mock(return_value=dict(info))
        worker=Worker(store,Mock(),self.root,{},events=Events(None),social={'twitter':client})
        tid=store.add(info['webpage_url'],{'items':['video']});row=store.next_task('twitter');task=Task(store,row);task.staged=True
        with patch('app.yt_task._media',side_effect=[BiliError('connection reset'),LocalWork(lambda:{'note':'saved'})]) as media:
            run_inline(social_plan(worker,task,info['webpage_url'],row['options'],{'video'}))
        self.assertEqual(media.call_count,2);self.assertEqual(media.call_args.args[4],'http://proxy')
        self.ninja.acquire.assert_called_once();self.ninja.release.assert_called_once()
