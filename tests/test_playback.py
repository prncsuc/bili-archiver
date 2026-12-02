import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from app.local_budget import LocalBudget
from app.playback import Playback, PlaybackError, encode_command, probe, SEGMENT_SECONDS
from app.scheduler import PipelineScheduler, Stage
from app.settings import Settings, SettingsError


class PreviewSettingsTest(unittest.TestCase):
    def test_volume_default_validation_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(tmp, {'BA_DOWNLOAD_DIR': tmp})
            self.assertEqual(settings.get('preview_volume'), 0)
            for invalid in (True, False, -1, 101, 0.5, '25', None):
                with self.assertRaises(SettingsError):
                    settings.update({'preview_volume': invalid})
            settings.update({'preview_volume': 35})
            self.assertEqual(Settings(tmp, {'BA_DOWNLOAD_DIR': tmp}).get('preview_volume'), 35)


class PreviewBudgetTest(unittest.TestCase):
    def test_local_work_and_preview_do_not_overlap(self):
        budget = LocalBudget()
        self.assertTrue(budget.enter_local())
        self.assertFalse(budget.enter_preview())
        budget.request_preview(1)
        self.assertFalse(budget.enter_local())
        budget.leave_local()
        self.assertTrue(budget.enter_preview())
        self.assertFalse(budget.enter_local())
        budget.leave_preview()
        budget.request_preview(-1)
        self.assertTrue(budget.enter_local())
        budget.leave_local()

    def test_scheduler_waits_for_preview_and_releases_local_slot(self):
        budget = LocalBudget()
        self.assertTrue(budget.enter_preview())
        finished = []
        scheduler = PipelineScheduler({}, lambda _: False, lambda *a: None,
                                      lambda tid, error: finished.append((tid, error)), RuntimeError, budget)
        def plan():
            yield Stage('local', 'fixture', lambda: 42)
        try:
            scheduler.add(1, 'bili', plan())
            scheduler.tick()
            self.assertFalse(scheduler.running)
            budget.leave_preview()
            deadline = time.monotonic() + 3
            while not finished and time.monotonic() < deadline:
                scheduler.tick()
                time.sleep(.01)
            self.assertEqual(finished, [(1, None)])
            self.assertEqual(budget.local, 0)
        finally:
            scheduler.close()


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg unavailable')
class PlaybackMediaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.source = cls.root / 'source.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=960x540:rate=30',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '18',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-c:a', 'aac',
                        str(cls.source)], check=True, timeout=30)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.tmp_cache = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_cache.cleanup)
        self.manager = Playback(self.tmp_cache.name, lambda p: p == self.source.resolve(), LocalBudget())
        self.addCleanup(self.manager.close)

    def test_real_segments_codec_bitrate_timestamps_cache_and_original(self):
        original = hashlib.sha256(self.source.read_bytes()).hexdigest()
        session = self.manager.create(self.source)
        token = session['id']
        self.assertEqual(self.manager.playlist(token).count(b'#EXTINF:'), 9)
        self.assertIn(b'#EXT-X-TARGETDURATION:2', self.manager.playlist(token))
        first = self.manager.segment(token, 0)
        second = self.manager.segment(token, 1)
        self.assertLess((len(first) + len(second)) * 8 / (2 * SEGMENT_SECONDS), 900000)
        for index, data in enumerate((first, second)):
            path = Path(self.tmp_cache.name) / f'test{index}.ts'
            path.write_bytes(data)
            info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                                      '-show_format', '-of', 'json', str(path)]))
            video = next(s for s in info['streams'] if s['codec_type'] == 'video')
            self.assertEqual(video['codec_name'], 'h264')
            self.assertLessEqual(video['height'], 480)
            self.assertLessEqual(video['width'], 854)
            self.assertEqual(video['pix_fmt'], 'yuv420p')
            self.assertAlmostEqual(float(video['start_time']), index * SEGMENT_SECONDS, delta=.1)
            audio = next(s for s in info['streams'] if s['codec_type'] == 'audio')
            self.assertEqual(audio['codec_name'], 'aac')
        with patch('app.playback.subprocess.Popen', side_effect=AssertionError('cache miss')):
            again = self.manager.create(self.source)
            self.assertEqual(self.manager.segment(again['id'], 1), second)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), original)

    def test_pause_stop_expiry_and_source_boundary(self):
        token = self.manager.create(self.source)['id']
        self.manager.touch(token, False)
        with self.assertRaises(PlaybackError) as caught:
            self.manager.segment(token, 0)
        self.assertEqual(caught.exception.code, 409)
        self.manager.touch(token, True)
        with self.assertRaises(PlaybackError):
            self.manager.segment(token, 9)
        self.manager.stop(token)
        with self.assertRaises(PlaybackError):
            self.manager.playlist(token)
        token = self.manager.create(self.source)['id']
        self.manager.sessions[token]['seen'] -= 61
        with self.assertRaises(PlaybackError):
            self.manager.playlist(token)
        with self.assertRaises(PlaybackError):
            self.manager.create(Path('/etc/passwd'))

    def test_original_change_invalidates_session(self):
        source = self.source
        token = self.manager.create(source)['id']
        with patch.object(self.manager, 'fingerprint', return_value='changed'):
            with self.assertRaises(PlaybackError) as caught:
                self.manager.playlist(token)
        self.assertEqual(caught.exception.code, 410)

    def test_stop_cancels_waiting_job_before_encoder_launch(self):
        self.manager.budget.enter_local()
        token = self.manager.create(self.source)['id']
        with concurrent.futures.ThreadPoolExecutor() as pool:
            with patch('app.playback.subprocess.Popen', side_effect=AssertionError('should not encode')):
                future = pool.submit(self.manager.segment, token, 0)
                deadline = time.monotonic() + 3
                while not self.manager.jobs and time.monotonic() < deadline:
                    time.sleep(.01)
                self.manager.stop(token)
                with self.assertRaises(PlaybackError):
                    future.result(timeout=3)
        self.manager.budget.leave_local()

    def test_close_kills_running_encoder_and_removes_partial_file(self):
        token = self.manager.create(self.source)['id']
        def slow_command(source, target, info, index):
            return [sys.executable, '-c', 'import pathlib,sys,time;pathlib.Path(sys.argv[1]).write_bytes(b"partial");time.sleep(30)', str(target)]
        with concurrent.futures.ThreadPoolExecutor() as pool:
            with patch('app.playback.encode_command', side_effect=slow_command):
                future = pool.submit(self.manager.segment, token, 0)
                deadline = time.monotonic() + 3
                while not self.manager.active_process and time.monotonic() < deadline:
                    time.sleep(.01)
                process = self.manager.active_process
                self.assertIsNotNone(process)
                self.manager.stop(token)
                with self.assertRaises(PlaybackError):
                    future.result(timeout=3)
                self.manager.close()
                self.assertIsNotNone(process.poll())
                self.assertEqual(list(Path(self.tmp_cache.name).rglob('*.part')), [])

    def test_last_partial_segment_and_duplicate_requests_share_cache(self):
        token = self.manager.create(self.source)['id']
        with concurrent.futures.ThreadPoolExecutor() as pool:
            a, b = [pool.submit(self.manager.segment, token, 8) for _ in range(2)]
            data = a.result(timeout=10)
            self.assertEqual(data, b.result(timeout=10))
        target = Path(self.tmp_cache.name) / 'last.ts'
        target.write_bytes(data)
        info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_format', '-of', 'json', str(target)]))
        self.assertAlmostEqual(float(info['format']['duration']), 2, delta=.1)

    def test_seek_revisions_cancel_old_requests_but_preserve_other_viewer(self):
        first = self.manager.create(self.source)['id']
        second = self.manager.create(self.source)['id']
        self.manager.budget.enter_local()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            a = pool.submit(self.manager.segment, first, 0, revision=0)
            b = pool.submit(self.manager.segment, second, 0, revision=0)
            deadline = time.monotonic() + 3
            while (not self.manager.jobs or len(next(iter(self.manager.jobs.values()))['waiters']) < 2) and time.monotonic() < deadline:
                time.sleep(.01)
            self.manager.seek(first, 12, 1)
            with self.assertRaises(PlaybackError) as caught:
                a.result(timeout=3)
            self.assertEqual(caught.exception.code, 409)
            self.assertFalse(b.done())
            self.manager.budget.leave_local()
            self.assertTrue(b.result(timeout=10))
        with self.assertRaises(PlaybackError):
            self.manager.segment(first, 0, revision=0)
        self.assertTrue(self.manager.segment(first, 6, revision=1))

    def test_seek_kills_obsolete_encoder_before_latest_position(self):
        token = self.manager.create(self.source)['id']
        real_command = encode_command
        def slow_first(source, target, info, index):
            if index == 0:
                return [sys.executable, '-c', 'import time;time.sleep(30)']
            return real_command(source, target, info, index)
        with concurrent.futures.ThreadPoolExecutor() as pool, patch('app.playback.encode_command', side_effect=slow_first):
            old = pool.submit(self.manager.segment, token, 0, revision=0)
            deadline = time.monotonic() + 3
            while not self.manager.active_process and time.monotonic() < deadline:
                time.sleep(.01)
            process = self.manager.active_process
            self.assertIsNotNone(process)
            self.manager.seek(token, 10, 1)
            self.assertTrue(self.manager.segment(token, 5, revision=1))
            self.assertIsNotNone(process.poll())
            with self.assertRaises(PlaybackError):
                old.result(timeout=3)

    def test_out_of_order_seek_and_heartbeat_do_not_revert_cursor(self):
        token = self.manager.create(self.source)['id']
        self.manager.seek(token, 14, 2)
        for position, revision in [(8, 1), (4, 2), (-1, 3), (1000, 3), (float('nan'), 3), (True, 3), (0, True)]:
            with self.assertRaises(PlaybackError):
                self.manager.seek(token, position, revision)
        with self.assertRaises(PlaybackError):
            self.manager.touch(token, False, revision=0)
        self.assertTrue(self.manager.sessions[token]['active'])
        self.assertEqual(self.manager.sessions[token]['seek_index'], 7)
        self.manager.touch(token, False, revision=2)
        self.assertFalse(self.manager.sessions[token]['active'])

    def test_cache_prune_is_confined_and_bounded(self):
        cache = Path(self.tmp_cache.name)
        outside = self.root / 'do-not-remove.txt'
        outside.write_text('keep')
        folder = cache / ('a' * 64)
        folder.mkdir()
        (folder / '000001.ts').write_bytes(b'x' * 1000)
        (folder / '000002.part').write_bytes(b'x')
        (folder / 'outside.ts').symlink_to(outside)
        self.manager.cache_limit = 0
        self.manager.prune()
        self.assertFalse((folder / '000001.ts').exists())
        self.assertFalse((folder / '000002.part').exists())
        self.assertEqual(outside.read_text(), 'keep')

    def test_silent_portrait_and_last_segment(self):
        portrait = self.root / 'portrait.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=size=180x320:rate=15',
                        '-t', '1', '-c:v', 'libx264', '-threads', '1', str(portrait)], check=True)
        info = probe(portrait)
        target = Path(self.tmp_cache.name) / 'portrait.ts'
        subprocess.run(encode_command(portrait, target, info, 0), check=True, timeout=30)
        streams = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                                     '-of', 'json', str(target)]))['streams']
        self.assertEqual(len(streams), 1)
        self.assertEqual((streams[0]['width'], streams[0]['height']), (180, 320))

    def test_fractional_fps_adjacent_segments_and_short_tail(self):
        source = self.root/'fractional.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=30000/1001', '-t', '4.4',
                        '-c:v', 'libx264', '-threads', '1', str(source)], check=True)
        info = probe(source)
        timings = []
        for index in range(3):
            target = Path(self.tmp_cache.name)/f'fractional{index}.ts'
            subprocess.run(encode_command(source, target, info, index), check=True, timeout=10)
            media = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                                        '-of', 'json', str(target)]))['streams'][0]
            start, length = float(media['start_time']), float(media['duration'])
            self.assertAlmostEqual(start, index * 2, delta=.05)
            timings.append((start, length))
        for previous, following in zip(timings, timings[1:]):
            self.assertLess(abs(previous[0] + previous[1] - following[0]), .05)
        self.assertAlmostEqual(timings[-1][1], info['duration'] - 4, delta=.05)
