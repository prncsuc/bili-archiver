import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.bili import BiliError, Client
from app.formats import subtitle_to_srt
from app.store import Store
from app.worker import Worker


def client_with(*responses):
    c = Client(Path(tempfile.mkdtemp()) / 'cookies.txt')
    c.playurl = Mock(side_effect=list(responses))
    return c


AUDIO = {'id': 30280, 'bandwidth': 320000, 'codecs': 'mp4a.40.2'}


class QualityTest(unittest.TestCase):
    def test_fetch_missing_high_quality(self):
        low = {'id': 80, 'width': 1920, 'height': 1080, 'codecs': 'avc1'}
        high = {'id': 120, 'width': 3840, 'height': 2160, 'codecs': 'hev1'}
        c = client_with({'accept_quality': [120, 80], 'dash': {'video': [low], 'audio': [AUDIO]}},
                        {'dash': {'video': [high]}})
        v, a, info = c.best_streams('BVtest', 1)
        self.assertEqual(v['id'], 120)
        self.assertFalse(info['limited'])

    def test_bili_fps_precedes_encoding_preference(self):
        low = {'id':80,'width':1920,'height':1080,'frameRate':'30','codecs':'avc1'}
        high = {'id':80,'width':1920,'height':1080,'frameRate':'60','codecs':'hev1'}
        c=client_with({'accept_quality':[80],'dash':{'video':[low,high],'audio':[AUDIO]}})
        v,_,_=c.best_streams('BVtest',1,codec='avc')
        self.assertEqual(v['frameRate'],'60')

    def test_limited_when_vip_missing(self):
        low = {'id': 32, 'width': 852, 'height': 480, 'codecs': 'avc1'}
        c = client_with({'accept_quality': [80, 32], 'dash': {'video': [low], 'audio': [AUDIO]}},
                        {'dash': {'video': [low]}})
        _, _, info = c.best_streams('BVtest', 1)
        self.assertTrue(info['limited'])

    def test_prefer_sdr_4k_over_dolby(self):
        dv = {'id': 126, 'width': 3840, 'height': 2160, 'codecs': 'dvh1'}
        sdr = {'id': 120, 'width': 3840, 'height': 2160, 'codecs': 'hev1'}
        c = client_with({'accept_quality': [126, 120], 'dash': {'video': [dv, sdr], 'audio': [AUDIO]}})
        v, _, info = c.best_streams('BVtest', 1)
        self.assertEqual(v['id'], 120)
        self.assertFalse(info['limited'])

    def test_no_silent_downgrade(self):
        c = Mock()
        c.best_streams.return_value = ({}, AUDIO, {'qn': 80, 'qn_name': '1080P', 'max_qn': 120,
                                                   'max_qn_name': '4K', 'width': 1920, 'height': 1080,
                                                   'codec': 'avc1', 'limited': True})
        w = Worker(Mock(), c, Path('/unused'), {})
        w.fetch = Mock()
        with self.assertRaises(BiliError):
            w.media(Mock(), 'BVtest', 1, Path('/unused'), True, True, {})
        w.fetch.assert_not_called()

    def test_subtitle_rollover(self):
        s = subtitle_to_srt({'body': [{'from': 59.9996, 'to': 61, 'content': '字幕'}]})
        self.assertIn('00:01:00,000', s)

    def test_sdr_fallback_needs_same_height(self):
        dv = {'id': 126, 'width': 3840, 'height': 2160, 'codecs': 'dvh1'}
        hfr = {'id': 116, 'width': 1920, 'height': 1080, 'codecs': 'avc1'}
        c = client_with({'accept_quality': [126, 116], 'dash': {'video': [dv, hfr], 'audio': [AUDIO]}})
        v, _, info = c.best_streams('BVtest', 1)
        self.assertEqual(v['id'], 126)  # 没有同分辨率普通版本时不降分辨率
        self.assertFalse(info['limited'])


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.s = Store(Path(tempfile.mkdtemp()) / 't.sqlite')

    def test_cancel_running_then_retry(self):
        tid = self.s.add('BV', {})
        self.assertEqual(self.s.next_task()['id'], tid)
        self.s.request_cancel(tid)
        self.assertTrue(self.s.is_cancelling(tid))
        self.s.finish(tid, 'cancelled')
        self.assertEqual(self.s.get(tid)['status'], 'cancelled')
        self.assertTrue(self.s.requeue(tid))
        self.assertFalse(self.s.is_cancelling(tid))
        self.s.next_task()
        self.s.finish(tid, 'done')
        self.assertEqual(self.s.get(tid)['status'], 'done')

    def test_finish_does_not_overwrite_requeued(self):
        tid = self.s.add('BV', {})
        self.s.next_task()
        self.s.finish(tid, 'failed')
        self.assertTrue(self.s.requeue(tid))
        self.s.finish(tid, 'failed')  # 迟到的旧写入
        self.assertEqual(self.s.get(tid)['status'], 'queued')

    def test_cannot_delete_running(self):
        tid = self.s.add('BV', {})
        self.s.next_task()
        self.assertFalse(self.s.delete_finished(tid))


class ResumeTest(unittest.TestCase):
    class Response:
        def __init__(self, body, status, headers):
            self.body = body
            self.status = status
            self.headers = headers

        def __enter__(self):
            from io import BytesIO
            self.stream = BytesIO(self.body)
            return self

        def __exit__(self, *args):
            return False

        def read(self, size=-1):
            return self.stream.read(size)

    def test_complete_file_416(self):
        import email.message
        import urllib.error
        d = Path(tempfile.mkdtemp())
        f = d / 'v.m4s'
        f.write_bytes(b'x' * 100)
        hdr = email.message.Message()
        hdr['Content-Range'] = 'bytes */100'
        c = Mock()
        c.headers.return_value = {}
        c.opener.open.side_effect = urllib.error.HTTPError('u', 416, 'range', hdr, None)
        w = Worker(Mock(), c, d, {})
        w.check = Mock()
        self.assertEqual(w._fetch(Mock(id=1), 'http://x', f, '视频'), f)
        self.assertEqual(f.stat().st_size, 100)

    def test_resume_validates_content_range_before_appending(self):
        d = Path(tempfile.mkdtemp())
        f = d / 'v.m4s'
        f.write_bytes(b'0123')
        c = Mock()
        c.headers.return_value = {}
        c.opener.open.return_value = self.Response(
            b'4567', 206, {'Content-Range': 'bytes 4-7/8', 'Content-Length': '4'})
        w = Worker(Mock(), c, d, {})
        w.check = Mock()
        self.assertEqual(w._fetch(Mock(id=1), 'http://x', f, '视频'), f)
        self.assertEqual(f.read_bytes(), b'01234567')

    def test_resume_discards_wrong_range_and_retries_from_zero(self):
        d = Path(tempfile.mkdtemp())
        f = d / 'v.m4s'
        f.write_bytes(b'0123')
        c = Mock()
        c.headers.return_value = {}
        c.opener.open.side_effect = [
            self.Response(b'0123', 206, {'Content-Range': 'bytes 0-3/8', 'Content-Length': '4'}),
            self.Response(b'01234567', 200, {'Content-Length': '8'}),
        ]
        w = Worker(Mock(), c, d, {})
        w.check = Mock()
        with patch('app.worker.time.sleep'):
            self.assertEqual(w.fetch(Mock(id=1), ['http://x'], f, '视频'), f)
        self.assertEqual(f.read_bytes(), b'01234567')
        self.assertEqual(c.opener.open.call_count, 2)

    def test_resume_rejects_partial_range_even_with_valid_start(self):
        d = Path(tempfile.mkdtemp())
        f = d / 'v.m4s'
        f.write_bytes(b'0123')
        c = Mock()
        c.headers.return_value = {}
        c.opener.open.return_value = self.Response(
            b'45', 206, {'Content-Range': 'bytes 4-5/8', 'Content-Length': '2'})
        w = Worker(Mock(), c, d, {})
        w.check = Mock()
        with self.assertRaisesRegex(BiliError, '未覆盖到文件末尾'):
            w._fetch(Mock(id=1), 'http://x', f, '视频')
        self.assertFalse(f.exists())

    def test_resume_rejects_unknown_total_content_range(self):
        d = Path(tempfile.mkdtemp())
        f = d / 'v.m4s'
        f.write_bytes(b'0123')
        c = Mock()
        c.headers.return_value = {}
        c.opener.open.return_value = self.Response(
            b'4567', 206, {'Content-Range': 'bytes 4-7/*', 'Content-Length': '4'})
        w = Worker(Mock(), c, d, {})
        w.check = Mock()
        with self.assertRaisesRegex(BiliError, '未覆盖到文件末尾或未声明总长度'):
            w._fetch(Mock(id=1), 'http://x', f, '视频')
        self.assertFalse(f.exists())


if __name__ == '__main__':
    unittest.main()
