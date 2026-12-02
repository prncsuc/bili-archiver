import tempfile
import unittest
from pathlib import Path
from app.store import Store


class TaskListingTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'tasks.sqlite')
        for i in range(135):
            tid=self.store.add('BV1Ss411o7Fb',{})
            self.store.update(tid,status='done',title=f'历史视频 {i:03d}')

    def tearDown(self):self.store.db.close();self.temp.cleanup()

    def test_old_task_search_uses_whole_database(self):
        found=self.store.page(query='历史视频 000')
        self.assertEqual(found['total'],1);self.assertEqual(found['items'][0]['id'],1)
        self.assertEqual(found['counts']['done'],135)
        self.assertEqual(self.store.page(query='#1')['items'][0]['id'],1)

    def test_snapshot_stable_after_new_task_and_page_bounds_after_deletion(self):
        first=self.store.page();second=self.store.page(page=2,anchor=first['anchor'])
        new=self.store.add('BV1Ss411o7Fb',{})
        again=self.store.page(page=2,anchor=first['anchor'])
        self.assertEqual([t['id'] for t in second['items']],[t['id'] for t in again['items']])
        self.assertEqual(again['new_count'],1);self.assertEqual(again['newest']['id'],new)
        self.assertEqual(self.store.page()['items'][0]['id'],new)
        self.assertEqual(self.store.page(page=999)['page'],7)
        self.assertEqual(self.store.page(state='attention')['total'],0)

    def test_search_is_literal_not_sql_like_pattern(self):
        self.assertEqual(self.store.page(query='%')['total'],0)
        self.assertEqual(self.store.page(query="' OR 1=1 --")['total'],0)
        for size in (0,500):
            with self.assertRaises(ValueError):self.store.page(size=size)
