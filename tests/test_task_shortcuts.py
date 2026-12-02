import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from app.file_labels import file_role, finished_videos
from app.store import Store


class TaskCleanupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'tasks.sqlite')
        self.addCleanup(self.store.db.close)
        self.now = 1800000000
        self.old = self.now - 40 * 86400
        self.recent = self.now - 5 * 86400

    def task(self, status='done', created=None, finished=None):
        tid = self.store.add('BV1Ss411o7Fb', {})
        self.store.update(tid, status=status, created=self.old if created is None else created, finished=finished)
        self.store.log(tid, 'fixture')
        return tid

    def test_preview_then_cleanup_old_terminal_records_only(self):
        old_ids = [self.task(status) for status in ('done', 'partial', 'failed', 'cancelled')]
        keep = [self.task(status) for status in ('queued', 'running', 'cancelling')]
        keep += [self.task(created=self.recent), self.task(finished=self.recent)]
        folder = self.root / 'archive'
        folder.mkdir()
        file = folder / 'video.mp4'
        file.write_bytes(b'keep')
        self.store.update(old_ids[0], folder=str(folder))
        with patch('app.store.time.time', return_value=self.now):
            preview = self.store.cleanup_finished(30)
            self.assertEqual(preview['count'], 4)
            self.assertEqual(len(self.store.list()), 9)
            result = self.store.cleanup_finished(30, True, preview['cutoff'], preview['anchor'])
        self.assertEqual(result['count'], 4)
        self.assertFalse(result['files_deleted'])
        self.assertEqual(file.read_bytes(), b'keep')
        for tid in old_ids:
            self.assertIsNone(self.store.get(tid))
            self.assertEqual(self.store.logs(tid), [])
        for tid in keep:
            self.assertIsNotNone(self.store.get(tid))

    def test_boundary_new_records_and_retries_are_kept(self):
        before = self.task()
        boundary = self.task(finished=self.now - 30 * 86400)
        retry = self.task(status='failed')
        with patch('app.store.time.time', return_value=self.now):
            preview = self.store.cleanup_finished(30)
            self.store.requeue(retry)
            added_later = self.task()
            result = self.store.cleanup_finished(30, True, preview['cutoff'], preview['anchor'])
        self.assertEqual(result['count'], 1)
        self.assertIsNone(self.store.get(before))
        for tid in (boundary, retry, added_later):
            self.assertIsNotNone(self.store.get(tid))

    def test_invalid_inputs_never_delete(self):
        tid = self.task()
        for days in (True, False, '30', None, 0, -1, 1.5, 36501):
            with self.assertRaises(ValueError):
                self.store.cleanup_finished(days)
        with patch('app.store.time.time', return_value=self.now):
            for cutoff, anchor in ((None, None), (self.now, 1), (float('nan'), 1),
                                   (float('inf'), 1), (self.old, -1), (self.old, True), (self.old, '1')):
                with self.assertRaises(ValueError):
                    self.store.cleanup_finished(30, True, cutoff, anchor)
        self.assertIsNotNone(self.store.get(tid))

    def test_old_queued_task_cancelled_now_is_not_old_history(self):
        for status in ('queued', 'failed'):
            tid = self.task(status=status, finished=self.old if status=='failed' else None)
            if status=='failed':
                self.assertTrue(self.store.requeue(tid))
            with patch('app.store.time.time', return_value=self.now):
                preview = self.store.cleanup_finished(30)
                self.store.request_cancel(tid)
                self.assertEqual(self.store.get(tid)['finished'], self.now)
                result = self.store.cleanup_finished(30, True, preview['cutoff'], preview['anchor'])
            self.assertEqual(result['count'], 0)
            self.assertIsNotNone(self.store.get(tid))

    def test_cleanup_closes_open_repair_and_is_idempotent(self):
        tid = self.task(status='failed')
        payload = json.dumps({'state': 'open'})
        self.store.db.execute('insert into repairs(id,task,revision,payload) values(?,?,1,?)', ('fixture',tid,payload))
        self.store.db.commit()
        with patch('app.store.time.time', return_value=self.now):
            preview = self.store.cleanup_finished(30)
            args = (30, True, preview['cutoff'], preview['anchor'])
            self.assertEqual(self.store.cleanup_finished(*args)['count'], 1)
            self.assertEqual(self.store.cleanup_finished(*args)['count'], 0)
        self.assertEqual(self.store.repair_state('fixture')['state'], 'removed')


class FileLabelsTest(unittest.TestCase):
    def test_resource_labels(self):
        examples = {
            'cover.jpg':'封面', 'P001_片名/cover.webp':'封面',
            'comments/comments.json':'评论', 'comments/comments.csv':'评论', 'comments/comments.html':'评论',
            'subtitles/zh.srt':'字幕', 'subtitles/zh.txt':'字幕',
            'danmaku/comments.ass':'弹幕 / 聊天', 'chat/sub.live_chat.json':'弹幕 / 聊天',
            'audio.webm':'音频', 'audio.m4a':'音频', 'audio.flac':'音频',
            '电影 [BVxx].mp4':'视频', 'video.mkv':'视频',
            'description.txt':'视频简介', 'metadata.json':'视频元数据',
            'media-info.json':'视频规格说明', 'manifest.json':'归档清单', 'unknown.txt':'其他文件',
        }
        for name, label in examples.items():
            with self.subTest(name=name):
                self.assertEqual(file_role(name)['label'], label)

    def entry(self, name, **kwargs):
        return {'name': name, 'path': '/downloads/'+name, 'size': 1, **file_role(name), **kwargs}

    def test_final_media_only_not_audio_temporary_or_missing(self):
        task = {'status': 'done', 'results': {'media': {'status': 'ok', 'file': '标题.mp4'}}}
        files = [self.entry(name) for name in ('标题.mp4', 'audio.webm', '.parts/merge.mp4', 'extra.mp4')]
        self.assertEqual([f['name'] for f in finished_videos(task, files)], ['标题.mp4'])
        self.assertEqual(finished_videos({**task, 'status':'running'}, files), [])
        self.assertEqual(finished_videos(task, files[1:]), [])

    def test_multiple_pages_and_legacy_finals(self):
        task = {'status': 'done', 'results': {
            'mediaP1': {'status':'ok','file':'同名.mp4'}, 'mediaP2': {'status':'ok','file':'同名.mp4'}}}
        files = [self.entry(name) for name in ('P001_第一集/同名.mp4', 'P002_第二集/同名.mp4', 'P003_旧集/同名.mp4')]
        self.assertEqual(len(finished_videos(task, files)), 2)
        self.assertEqual(len(finished_videos({'status':'done'}, [self.entry('video.mp4')])), 1)
        self.assertEqual(len(finished_videos({'status':'done'}, [self.entry('旧成品.mp4',media={'fps':60})])), 1)

    def test_output_title_looking_like_internal_name_is_not_lost(self):
        task = {'status':'done', 'results':{'media':{'status':'ok','file':'video-design.mp4'}}}
        self.assertEqual(len(finished_videos(task,[self.entry('video-design.mp4')])), 1)
