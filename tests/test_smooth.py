from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from app.local_budget import LocalBudget
from app.playback import Playback, PlaybackError, encode_command
from app.preview_accel import Acceleration, hardware_command
from app.smooth_gate import GateError, measure


class SmoothGateStartTest(unittest.TestCase):
    def test_start_temperature_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'fixture.mp4'
            source.touch()
            for milli, allowed in ((54875, True), (62000, True), (65000, True),
                                   (65001, False), (80000, False), ('bad', False)):
                with self.subTest(milli=milli), patch('app.smooth_gate.Playback') as playback:
                    manager = playback.return_value
                    with patch.dict(os.environ, {'BA_PREVIEW_RENDER': ''}):
                        manager.accel = Acceleration()
                    sensor = Path(tmp)/'temp'
                    sensor.write_text(str(milli))
                    manager.accel.sensor = sensor
                    manager.create.return_value = {'id': 'fixture', 'segment_seconds': 4,
                                                   'backend': 'hybrid', 'duration': 200}
                    manager.segment.side_effect = RuntimeError('first fragment reached')
                    if allowed:
                        with self.assertRaisesRegex(RuntimeError, 'first fragment reached'):
                            measure(source)
                        manager.segment.assert_called_once_with('fixture', 33)
                    else:
                        message = '无法读取 Tctl' if milli == 'bad' else f'Tctl {milli/1000:.3f}°C'
                        with self.assertRaisesRegex(GateError, message):
                            measure(source)
                        manager.create.assert_not_called()
                        manager.segment.assert_not_called()
                    manager.close.assert_called_once()


class SmoothTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.sensor=self.root/'temp';self.sensor.write_text('42000')
        self.source=self.root/'a.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=160x90:rate=24','-t','9',
                        '-threads','1','-c:v','libx264',str(self.source)],check=True)
        # Force a deterministic execution failure for this fake node. Test fallback
        # with the real FFmpeg, not a fabricated successful hardware transcode.
        with patch.dict(os.environ,{'BA_PREVIEW_RENDER':'/dev/dri/nonexistent-test-node'}), \
                patch('app.preview_accel.profiles',return_value={'VAProfileH264High'}), \
                patch('app.preview_accel.tctl_path',return_value=self.sensor):
            self.m=Playback(self.root/'cache',lambda p:p==self.source,LocalBudget())
        self.addCleanup(self.m.close)

    def test_failure_keeps_four_second_timeline_and_reports_fallback(self):
        s=self.m.create(self.source);sid=s['id']
        self.assertEqual(s['backend'],'hybrid');self.assertEqual(s['segment_seconds'],4)
        self.assertIn(b'#EXTINF:1.000000',self.m.playlist(sid))
        for i in (1,2):
            data=self.m.segment(sid,i);path=self.root/f'{i}.ts';path.write_bytes(data)
            streams=json.loads(subprocess.check_output(['ffprobe','-v','error','-of','json','-show_streams',str(path)]))['streams']
            self.assertAlmostEqual(float(streams[0]['start_time']),i*4,delta=.05)
        self.assertEqual(self.m.touch(sid)['backend'],'cpu')

    def test_temperature_recovers_in_stages_and_sensor_failure_restarts_hold(self):
        accel = self.m.accel
        clock = [0]
        with patch('app.preview_accel.time.monotonic', side_effect=lambda:clock[0]):
            for temp, name in ((42,'480p30'), (70,'360p24'), (75,'270p15')):
                self.sensor.write_text(str(temp * 1000))
                self.assertEqual(accel.temperature(), temp)
                self.assertEqual(accel.preview_profile()['name'], name)
            self.sensor.write_text('80000')
            with self.assertRaises(ValueError):accel.temperature()
            self.sensor.write_text('64000')
            with self.assertRaises(ValueError):accel.temperature()
            clock[0] = 4
            self.sensor.write_text('unreadable')
            with self.assertRaises(ValueError):accel.temperature()
            self.sensor.write_text('64000')
            with self.assertRaises(ValueError):accel.temperature()
            clock[0] = 8
            with self.assertRaises(ValueError):accel.temperature()
            clock[0] = 9
            self.assertEqual(accel.temperature(), 64)
            self.assertEqual(accel.preview_profile()['name'], '270p15')
            for t, name in ((10,'270p15'), (15,'360p24'), (16,'360p24'), (21,'480p30')):
                clock[0] = t
                accel.temperature()
                self.assertEqual(accel.preview_profile()['name'], name)

    def test_cpu_fallback_not_launched_over_active_merge(self):
        s=self.m.create(self.source);budget=self.m.budget;budget.enter_local()
        with patch.object(self.m,'_run_encoder',return_value=1) as execute:
            with self.assertRaises(PlaybackError) as e:self.m.segment(s['id'],0)
            self.assertEqual(execute.call_count,1);self.assertIn('硬解不可用',str(e.exception))
        budget.leave_local()

    def test_same_fragment_waiters_resume_after_encoder_is_reaped(self):
        token = self.m.create(self.source)['id']
        accel = self.m.accel
        clock = [0]
        processes = []
        reaped = threading.Event()
        second_attached = threading.Event()
        sensor_read = threading.Event()
        reading = [42000]

        def read():
            if reading[0] == 69000:sensor_read.set()
            return str(reading[0])

        class Process:
            returncode = None

            def poll(self):return self.returncode

            def terminate(self):pass

            def wait(self, timeout):
                self.returncode = -15
                reaped.set()

        def spawn(command, **kwargs):
            self.assertTrue(all(p.returncode is not None for p in processes))
            self.assertIn('vaapi', command)
            p = Process()
            processes.append(p)
            Path(command[-1]).write_bytes(b'partial' if len(processes)==1 else b'complete')
            if len(processes) == 1:
                self.assertEqual(command[command.index('-b:v')+1], '550k')
                reading[0] = 80000
            else:
                self.assertEqual(command[command.index('-b:v')+1], '180k')
                self.assertEqual(command[command.index('-r')+1], '15')
                p.returncode = 0
            return p

        token2 = self.m.create(self.source)['id']
        with ThreadPoolExecutor(2) as pool, \
             patch.object(accel.sensor.__class__, 'read_text', side_effect=read), \
             patch('app.preview_accel.time', monotonic=lambda:clock[0]), \
             patch('app.playback.subprocess.Popen', side_effect=spawn):
            try:
                first = pool.submit(self.m.segment, token, 0)
                self.assertTrue(reaped.wait(3))
                second = pool.submit(self.m.segment, token2, 0, lambda:second_attached.set() or False)
                self.assertTrue(second_attached.wait(3))
                self.assertFalse(first.done() or second.done())
                self.assertEqual(len(processes), 1)
                self.assertFalse(self.m.failed_gpu)
                with self.m.condition:
                    reading[0] = 69000
                    self.m.condition.notify_all()
                self.assertTrue(sensor_read.wait(3))
                with self.m.condition:
                    clock[0] = 5
                    self.m.condition.notify_all()
                self.assertEqual(first.result(3), b'complete')
                self.assertEqual(second.result(3), b'complete')
                self.assertEqual(len(processes), 2)
                self.assertEqual(self.m.segment(token, 0), b'complete')
                self.assertEqual(len(processes), 2)
                self.assertEqual(len(list(self.m.cache.glob('*/*.ts'))), 1)
            finally:
                self.m.stop(token)
                self.m.stop(token2)

    def test_seek_and_close_cancel_thermal_wait_without_spawning(self):
        token = self.m.create(self.source)['id']
        self.sensor.write_text('80000')
        attached = threading.Event()
        with ThreadPoolExecutor(1) as pool, patch('app.playback.subprocess.Popen') as spawn:
            try:
                old = pool.submit(self.m.segment, token, 0, lambda:attached.set() or False, 0)
                self.assertTrue(attached.wait(3))
                self.m.seek(token, 4, 1)
                with self.assertRaises(PlaybackError) as caught:old.result(3)
                self.assertEqual(caught.exception.code, 409)
                attached.clear()
                new = pool.submit(self.m.segment, token, 1, lambda:attached.set() or False, 1)
                self.assertTrue(attached.wait(3))
                self.m.stop(token)
                with self.assertRaises(PlaybackError) as caught:new.result(3)
                self.assertEqual(caught.exception.code, 410)
                spawn.assert_not_called()
            finally:
                self.m.stop(token)

    def test_codec_selection_and_encode_path(self):
        info={'codec':'h264','codec_profile':'High','hdr':False,'pixel_format':'yuv420p','fps':30,'width':3840,'height':2160,'duration':11,'segment_seconds':4}
        self.assertTrue(self.m.accel.select(info));self.assertFalse(self.m.accel.select({**info,'hdr':True}))
        self.assertFalse(self.m.accel.select({**info,'codec':'av1'}))
        cmd=hardware_command(encode_command(self.source,self.root/'t.ts',info,2),info,self.m.accel.device)
        self.assertEqual(cmd[cmd.index('-ss')+1],'8');self.assertEqual(cmd[cmd.index('-t')+1],'3.000000')
        self.assertLess(cmd.index('-hwaccel'),cmd.index('-i'));self.assertIn('libx264',cmd)
        self.assertIn('hwdownload',cmd[cmd.index('-vf')+1]);self.assertIn('scale_vaapi',cmd[cmd.index('-vf')+1])
