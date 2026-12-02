import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.events import Events
from app.ninja import Ninja
from app.updater import _key
from app.youtube import YouTube, is_youtube, pick_best, video_id


def vf(fid, h, fps, codec='vp09', w=None, hdr='SDR', tbr=1000):
    return {'format_id': fid, 'height': h, 'width': w or h * 16 // 9, 'fps': fps, 'vcodec': codec,
            'acodec': 'none', 'dynamic_range': hdr, 'tbr': tbr, 'protocol': 'https'}


AUD = [{'format_id': '140', 'vcodec': 'none', 'acodec': 'mp4a.40.2', 'abr': 129},
       {'format_id': '251', 'vcodec': 'none', 'acodec': 'opus', 'abr': 140}]


class PickTest(unittest.TestCase):
    def test_resolution_then_fps(self):
        fs = [vf('137', 1080, 30, 'avc1'), vf('299', 1080, 60, 'avc1'), vf('313', 2160, 30),
              vf('315', 2160, 60), vf('401', 2160, 60, 'av01')] + AUD
        v, a, info = pick_best(fs)
        self.assertEqual((v['height'], v['fps']), (2160, 60))
        self.assertEqual(v['format_id'], '315')  # 同分辨率帧率时 VP9 优先于 AV1（兼容性）
        self.assertEqual(a['format_id'], '251')
        self.assertEqual(info['format_id'], '315+251')

    def test_sdr_preferred_same_size(self):
        fs = [vf('337', 2160, 60, hdr='HDR10'), vf('315', 2160, 60)] + AUD
        v, _, _ = pick_best(fs)
        self.assertEqual(v['format_id'], '315')

    def test_fractional_fps_is_not_rounded_before_selection(self):
        fs = [vf('5994', 2160, 59.94, 'vp09'), vf('60', 2160, 60, 'av01')] + AUD
        v, _, _ = pick_best(fs)
        self.assertEqual(v['format_id'], '60')

    def test_fractional_fps_string_is_parsed(self):
        fs = [vf('5994', 2160, '60000/1001', 'vp09'), vf('60', 2160, 60, 'av01')] + AUD
        v, _, _ = pick_best(fs)
        self.assertEqual(v['format_id'], '60')

    def test_hdr_kept_if_only_option(self):
        fs = [vf('337', 2160, 60, hdr='HDR10'), vf('299', 1080, 60, 'avc1')] + AUD
        v, _, _ = pick_best(fs)
        self.assertEqual(v['format_id'], '337')  # 不为了 SDR 降分辨率

    def test_vertical_video(self):
        fs = [vf('a', 1920, 30, w=1080), vf('b', 1280, 60, w=720)] + AUD
        v, _, _ = pick_best(fs)
        self.assertEqual(v['format_id'], 'a')

    def test_urls(self):
        self.assertTrue(is_youtube('https://youtu.be/aqz-KE-bpKQ?t=3'))
        self.assertEqual(video_id('https://www.youtube.com/watch?list=x&v=aqz-KE-bpKQ'), 'aqz-KE-bpKQ')
        self.assertEqual(video_id('https://www.youtube.com/shorts/aqz-KE-bpKQ'), 'aqz-KE-bpKQ')
        self.assertFalse(is_youtube('https://www.bilibili.com/video/BV1Ss411o7Fb'))


class ResolveQualityTest(unittest.TestCase):
    class Ninja:
        def acquire(self):
            return ''

        def release(self):
            pass

    def test_clean_cookie_parse_replaces_same_resolution_lower_fps_parse(self):
        root = Path(tempfile.mkdtemp())
        yt = YouTube(root, self.Ninja(), {})
        yt.cookie_file.write_text(
            '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tfixture\n',
            encoding='utf-8')

        def info(fps, warnings):
            return {'id': 'abcdefghijk',
                    'webpage_url': 'https://www.youtube.com/watch?v=abcdefghijk',
                    'formats': [vf(str(fps), 2160, fps)],
                    '_ba_format_warnings': warnings}

        yt.extract = Mock(side_effect=[
            info(30, ['formats missing']), info(30, ['formats missing']),
            info(30, ['formats missing']), info(30, ['formats missing']),
            info(60, []),
        ])
        with patch('app.youtube.time.sleep'):
            selected, used_cookies, _ = yt.resolve(
                'https://www.youtube.com/watch?v=abcdefghijk', lambda _message: None)
        self.assertTrue(used_cookies)
        self.assertEqual(selected['formats'][0]['fps'], 60)


class NinjaTest(unittest.TestCase):
    def test_only_stops_what_it_started(self):
        n = Ninja('http://x', 'tok', 'http://p', idle_stop=0, log=lambda m: None)
        calls = []
        n._call = lambda m, p: calls.append(p) or ({'running': False} if p.endswith('status') else {})
        works = iter([False, True])
        n.proxy_works = lambda tries=1, url=None: next(works)
        with patch('time.sleep'):
            self.assertEqual(n.acquire(), 'http://p')
        self.assertIn('/api/kernel/start', calls)
        self.assertTrue(n.started_by_us)

    def test_does_not_start_when_proxy_already_works(self):
        n = Ninja('http://x', 'tok', 'http://p', log=lambda m: None)
        n._call = lambda *a: self.fail('不应调用 Ninja 接口')
        n.proxy_works = lambda tries=1, url=None: True
        n.acquire()
        n.release()
        self.assertFalse(n.started_by_us)
        self.assertIsNone(n._watch)

    def test_forget_kernel_restarted_by_user(self):
        n = Ninja('http://x', 'tok', 'http://p', log=lambda m: None)
        n.started_by_us, n.started_at = True, 1_000_000.0
        n._call = lambda m, p: {'running': True, 'started_at': '2026-11-11T10:00:00Z'}
        n._forget_if_not_ours()
        self.assertFalse(n.started_by_us)

    def test_keep_own_kernel(self):
        import datetime as dt
        n = Ninja('http://x', 'tok', 'http://p', log=lambda m: None)
        now = time.time()
        n.started_by_us, n.started_at = True, now
        iso = dt.datetime.fromtimestamp(now + 3, dt.timezone.utc).isoformat()
        n._call = lambda m, p: {'running': True, 'started_at': iso}
        n._forget_if_not_ours()
        self.assertTrue(n.started_by_us)

    def test_direct_when_not_configured(self):
        n = Ninja('', '', '', log=lambda m: None)
        self.assertEqual(n.acquire(), '')


class EventsTest(unittest.TestCase):
    def test_dedup_and_recover(self):
        p = Path(tempfile.mkdtemp()) / 'e.json'
        e = Events(p)
        e.raise_('k', 'msg')
        e.raise_('k', 'msg')
        e.clear('k')
        e.clear('k')
        d = json.loads(p.read_text())
        self.assertEqual(d['open'], {})
        self.assertEqual([x['level'] for x in d['log']], ['error', 'ok'])


class VersionTest(unittest.TestCase):
    def test_compare(self):
        self.assertGreater(_key('2026.10.26'), _key('2026.10.21'))
        self.assertGreater(_key('2026.11.1'), _key('2026.10.26'))
        self.assertEqual(_key('2026.10.26'), _key('2026.10.26'))


_ = time
