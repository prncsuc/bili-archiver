import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app.settings import Settings, SettingsError, check_template, render_folder
from app.worker import Worker, safe


def make(tmp, **env):
    root = Path(tmp) / 'dl'
    root.mkdir(exist_ok=True)
    e = {'BA_DOWNLOAD_DIR': str(root), 'BA_ALLOWED_ROOTS': str(root), **env}
    return Settings(Path(tmp), e), root


class SettingsTest(unittest.TestCase):
    def test_default_and_persist(self):
        with tempfile.TemporaryDirectory() as d:
            s, root = make(d)
            self.assertEqual(s.download_dir(), root)
            s.update({'download_dir': str(root / '视频' / 'B站')})
            self.assertTrue((root / '视频' / 'B站').is_dir())
            s2, _ = make(d)
            self.assertEqual(s2.download_dir(), root / '视频' / 'B站')

    def test_reject_outside_roots(self):
        with tempfile.TemporaryDirectory() as d:
            s, root = make(d)
            for bad in ('/etc', str(root / '..' / 'data'), 'relative/path', str(root) + '_x'):
                with self.assertRaises(SettingsError):
                    s.update({'download_dir': bad})
            self.assertEqual(s.download_dir(), root)

    def test_reject_symlink_escape(self):
        with tempfile.TemporaryDirectory() as d:
            s, root = make(d)
            outside = Path(d) / 'outside'
            outside.mkdir()
            (root / 'link').symlink_to(outside)
            with self.assertRaises(SettingsError):
                s.update({'download_dir': str(root / 'link')})

    def test_template(self):
        self.assertEqual(check_template('/{up}/{title}_{id}/'), '{up}/{title}_{id}')
        for bad in ('{up}/{title}', '{up}/../{id}', '{nope}/{id}', ''):
            with self.assertRaises(SettingsError):
                check_template(bad)
        p = render_folder('{up}/{year}/{title}_{id}', {'up': 'A/B', 'title': '..', 'id': 'BV1', 'year': ''}, safe)
        self.assertEqual(p.parts, ('A_B', '_BV1'))

    def test_list_dirs_bounded(self):
        with tempfile.TemporaryDirectory() as d:
            s, root = make(d)
            (root / 'a').mkdir()
            (root / '.hidden').mkdir()
            r = s.list_dirs(str(root))
            self.assertEqual(r['dirs'], ['a'])
            self.assertEqual(r['parent'], '')
            with self.assertRaises(SettingsError):
                s.list_dirs('/')


class WorkerDirTest(unittest.TestCase):
    def test_task_dir_and_low_disk(self):
        with tempfile.TemporaryDirectory() as d:
            s, root = make(d, BA_MIN_FREE_GB='0')
            w = Worker(Mock(), Mock(), root, s)
            t = Mock(row={'options': {}})
            f = w.make_folder(t, 'youtube', {'up': 'Ch', 'uid': 'UC1', 'title': 'T', 'id': 'abc'})
            self.assertEqual(f, root / 'YouTube' / 'Ch_UC1' / 'T_abc')
            t.set.assert_called_with(folder=str(f))
            s.data['min_free_gb'] = 10 ** 6
            with self.assertRaises(Exception):
                w.task_root(t)


_ = json
