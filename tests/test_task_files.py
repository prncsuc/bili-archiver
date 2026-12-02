import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from app.settings import Settings
from app.store import Store
from app.task_files import remove_task_files, TaskFilesError


class TaskFilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        self.data.mkdir()
        self.downloads = self.root / 'downloads'
        self.downloads.mkdir()
        self.settings = Settings(self.data, {'BA_DOWNLOAD_DIR': str(self.downloads),
                                            'BA_ALLOWED_ROOTS': str(self.downloads)})
        self.store = Store(self.data / 'tasks.sqlite')
        self.addCleanup(self.store.db.close)

    def task(self, folder='channel/video', status='done'):
        tid = self.store.add('BV1Ss411o7Fb', {'items': ['video']})
        target = Path(folder)
        if not target.is_absolute():
            target = self.downloads / target
        target.mkdir(parents=True, exist_ok=True)
        (target / 'video.mp4').write_bytes(b'fixture')
        self.store.update(tid, status=status, folder=str(target))
        return tid, target

    def cleanup(self, task, tasks):
        remove_task_files(task, tasks, self.settings, self.downloads, self.data)

    def test_default_only_removes_record(self):
        tid, folder = self.task()
        self.store.log(tid, 'fixture')
        self.assertTrue(self.store.delete_finished(tid))
        self.assertIsNone(self.store.get(tid))
        self.assertEqual(self.store.logs(tid), [])
        self.assertEqual((folder / 'video.mp4').read_bytes(), b'fixture')

    def test_opt_in_removes_nested_and_partial_files_only_in_task(self):
        tid, folder = self.task()
        (folder / 'subtitles').mkdir()
        (folder / 'subtitles' / 'zh.srt').write_text('fixture')
        (folder / '.stream.part').write_bytes(b'partial')
        sibling = folder.parent / 'keep.txt'
        sibling.write_text('keep')
        self.assertTrue(self.store.delete_finished(tid, cleanup=self.cleanup))
        self.assertFalse(folder.exists())
        self.assertEqual(sibling.read_text(), 'keep')
        self.assertIsNone(self.store.get(tid))

    def test_missing_folder_and_legacy_relative_folder(self):
        tid, folder = self.task()
        self.store.update(tid, folder='channel/video')
        self.assertTrue(self.store.delete_finished(tid, cleanup=self.cleanup))
        self.assertFalse(folder.exists())
        for value in ('channel/already-gone', None):
            tid = self.store.add('BV1Ss411o7Fb', {})
            self.store.update(tid, status='failed', folder=value)
            self.assertTrue(self.store.delete_finished(tid, cleanup=self.cleanup))

    def test_active_states_never_invoke_cleanup(self):
        for status in ('queued', 'running', 'cancelling'):
            tid, folder = self.task(status, status=status)
            with patch('app.task_files.shutil.rmtree') as delete:
                self.assertFalse(self.store.delete_finished(tid, cleanup=self.cleanup))
                delete.assert_not_called()
            self.assertTrue(folder.exists())

    def test_roots_ancestors_data_and_outside_are_refused(self):
        self.settings.data['download_dir'] = str(self.downloads / 'channel' / 'future')
        for target in (self.downloads, self.downloads / 'channel', self.data, self.root / 'outside'):
            tid, folder = self.task(str(target))
            with self.assertRaises(TaskFilesError):
                self.store.delete_finished(tid, cleanup=self.cleanup)
            self.assertTrue(folder.exists())
            self.assertIsNotNone(self.store.get(tid))
            self.store.delete_finished(tid)

    def test_shared_and_nested_task_directories_are_refused(self):
        tid, folder = self.task()
        for relative in ('channel/video', 'channel/video/sub', 'channel'):
            other = self.store.add('BV1Ss411o7Fb', {})
            self.store.update(other, status='done', folder=str(self.downloads / relative))
            with self.assertRaisesRegex(TaskFilesError, '其他任务'):
                self.store.delete_finished(tid, cleanup=self.cleanup)
            self.assertTrue(folder.exists())
            self.store.delete_finished(other)

    def test_running_pipeline_is_refused_even_with_old_folder(self):
        tid, _ = self.task()
        other = self.store.add('BV1Ss411o7Fb', {})
        self.store.update(other, status='running')
        with self.assertRaisesRegex(TaskFilesError, '正在处理'):
            self.store.delete_finished(tid, cleanup=self.cleanup)
        self.store.update(other, folder=str(self.downloads / 'unrelated-old-folder'))
        with self.assertRaisesRegex(TaskFilesError, '正在处理'):
            self.store.delete_finished(tid, cleanup=self.cleanup)

    def test_symlink_path_refused_inner_link_does_not_follow(self):
        tid, folder = self.task()
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('keep')
        (folder / 'linked').symlink_to(outside, target_is_directory=True)
        self.assertTrue(self.store.delete_finished(tid, cleanup=self.cleanup))
        self.assertEqual((outside / 'keep').read_text(), 'keep')
        alias = self.downloads / 'alias'
        alias.symlink_to(outside, target_is_directory=True)
        tid = self.store.add('BV1Ss411o7Fb', {})
        self.store.update(tid, status='done', folder=str(alias))
        with self.assertRaises(TaskFilesError):
            self.store.delete_finished(tid, cleanup=self.cleanup)
        self.assertIsNotNone(self.store.get(tid))
        self.assertTrue(alias.is_symlink())

    def test_mount_point_and_cleanup_failure_keep_record(self):
        tid, folder = self.task()
        with patch.object(Path, 'is_mount', return_value=True):
            with self.assertRaises(TaskFilesError):
                self.store.delete_finished(tid, cleanup=self.cleanup)
        with patch('app.task_files.shutil.rmtree', side_effect=PermissionError('fixture')):
            with self.assertRaises(PermissionError):
                self.store.delete_finished(tid, cleanup=self.cleanup)
        self.assertIsNotNone(self.store.get(tid))
        self.assertTrue(folder.exists())

    def test_stat_permission_failure_does_not_look_like_missing_files(self):
        tid, folder = self.task()
        original = Path.stat
        def denied(path, *args, **kwargs):
            if path == folder:
                raise PermissionError('fixture')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'stat', denied):
            with self.assertRaises(PermissionError):
                self.store.delete_finished(tid, cleanup=self.cleanup)
        self.assertIsNotNone(self.store.get(tid))
        self.assertTrue(folder.exists())

    def test_retry_cannot_start_during_cleanup(self):
        tid, _ = self.task(status='failed')
        entered, proceed = threading.Event(), threading.Event()
        result = []
        def blocked(task, tasks):
            entered.set()
            if not proceed.wait(2):
                raise TimeoutError('fixture')
            self.cleanup(task, tasks)
        delete = threading.Thread(target=lambda: result.append(self.store.delete_finished(tid, blocked)))
        delete.start()
        self.assertTrue(entered.wait(2))
        retry = threading.Thread(target=lambda: result.append(self.store.requeue(tid)))
        retry.start()
        proceed.set()
        delete.join(3)
        retry.join(3)
        self.assertFalse(delete.is_alive() or retry.is_alive())
        self.assertEqual(sorted(result), [False, True])
        self.assertIsNone(self.store.get(tid))


class TaskDeleteApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.downloads = Path(cls.tmp.name) / 'downloads'
        cls.downloads.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith('BA_')}
        env.update(BA_DATA_DIR=str(Path(cls.tmp.name) / 'data'), BA_DOWNLOAD_DIR=str(cls.downloads),
                   BA_ALLOWED_ROOTS=str(cls.downloads), BA_WEB_PASSWORD='', BA_YOUTUBE='0', BA_AUTO_UPDATE='0')
        vendor = Path.home() / 'bili-dev/vendor'
        if vendor.exists():
            env['PYTHONPATH'] = str(vendor) + os.pathsep + env.get('PYTHONPATH', '')
        code = '''from app import server
for n in range(1, 6):
    tid=server.store.add('BV1Ss411o7Fb', {})
    folder=server.DOWN/str(n)
    folder.mkdir()
    (folder/'video.mp4').write_bytes(b'fixture')
    server.store.update(tid,status='done',folder=str(folder))
srv=server.ThreadingHTTPServer(('127.0.0.1',0),server.H)
print(srv.server_port,flush=True)
srv.serve_forever()
'''
        cls.proc = subprocess.Popen([sys.executable, '-u', '-c', code], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        port = cls.proc.stdout.readline().strip()
        if not port.isdigit():
            raise RuntimeError(cls.proc.stderr.read())
        cls.base = 'http://127.0.0.1:' + port

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.communicate(timeout=10)
        cls.tmp.cleanup()

    def call(self, path, data=None):
        req = urllib.request.Request(self.base + path, headers={'Content-Type': 'application/json'},
                                     data=None if data is None else json.dumps(data).encode())
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    def test_default_and_opt_in_contract(self):
        self.assertEqual(self.call('/api/tasks/1/delete', {}), (200, {'ok': True, 'files_deleted': False}))
        self.assertTrue((self.downloads / '1' / 'video.mp4').exists())
        self.assertEqual(self.call('/api/tasks/2/delete', {'delete_files': True}),
                         (200, {'ok': True, 'files_deleted': True}))
        self.assertFalse((self.downloads / '2').exists())
        self.assertEqual(self.call('/api/tasks/2')[0], 404)

    def test_strict_boolean_validation_keeps_record_and_files(self):
        for value in ('true', 1, None, [], {}):
            self.assertEqual(self.call('/api/tasks/3/delete', {'delete_files': value})[0], 400)
        self.assertEqual(self.call('/api/tasks/3/delete', [True])[0], 400)
        self.assertTrue((self.downloads / '3' / 'video.mp4').exists())
        self.assertEqual(self.call('/api/tasks/3')[0], 200)

    def test_filesystem_failure_keeps_record(self):
        target = self.downloads / '4'
        (target / 'video.mp4').unlink()
        target.rmdir()
        target.write_text('not a folder')
        code, body = self.call('/api/tasks/4/delete', {'delete_files': True})
        self.assertEqual(code, 409)
        self.assertIn('不能自动删除', body['error'])
        self.assertEqual(self.call('/api/tasks/4')[0], 200)
        self.assertEqual(target.read_text(), 'not a folder')
