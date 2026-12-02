import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.media_names import video_name
from app.rename_media import migrate
from app.store import Store


class MediaNamesTest(unittest.TestCase):
    def test_portable_byte_length_extension_and_multipart_identity(self):
        name=video_name('中文🎬'*100+'/../\x00:"片名','BV1Ss411o7Fb','.mkv',2,'第二集')
        self.assertLessEqual(len(name.encode()),235)
        self.assertTrue(name.endswith(' - P002 第二集 [BV1Ss411o7Fb].mkv'))
        self.assertNotIn('/',name);self.assertNotIn('\x00',name)
        self.assertTrue(video_name('CON','id','.mp4').startswith('_CON'))
        self.assertNotEqual(video_name('同名','id1','.mp4'),video_name('同名','id2','.mp4'))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.data=self.root/'data';self.data.mkdir()
        self.folder=self.root/'downloads'/'entry';self.folder.mkdir(parents=True)
        self.store=Store(self.data/'tasks.sqlite');self.addCleanup(self.store.db.close)
        self.tid=self.store.add('BV1Ss411o7Fb',{'items':['video']})
        self.store.update(self.tid,status='done',title='测试标题',bvid='BV1Ss411o7Fb',folder=str(self.folder))
        self.store.result(self.tid,'media',{'status':'ok','file':'video.mp4','width':1920})
        (self.folder/'video.mp4').write_bytes(b'unchanged-media-payload')
        self.facts={'file':'video.mp4','width':1920,'fps':60,'subtitles':{'state':'saved'}}
        (self.folder/'media-info.json').write_text(json.dumps(self.facts))
        (self.folder/'media-info.txt').write_text('文件：video.mp4\n帧率：60\n')
        (self.folder/'manifest.json').write_text(json.dumps({'title':'测试标题','bvid':'BV1Ss411o7Fb',
            'results':{'media':{'file':'video.mp4','status':'ok'}}}))

    def run_migration(self,apply=True):
        return migrate(self.data,self.root/'downloads',[self.root/'downloads'],apply)

    def test_existing_media_renamed_with_database_and_sidecars_and_idempotent(self):
        before=(self.folder/'video.mp4').stat().st_ino
        self.assertEqual(self.run_migration(False)['planned'],1)
        self.assertTrue((self.folder/'video.mp4').exists())
        result=self.run_migration();self.assertEqual(result['renamed'],1)
        filename=self.store.get(self.tid)['results']['media']['file']
        self.assertEqual(filename,'测试标题 [BV1Ss411o7Fb].mp4')
        self.assertEqual((self.folder/filename).stat().st_ino,before)
        self.assertFalse((self.folder/'video.mp4').exists())
        self.assertEqual(json.loads((self.folder/'media-info.json').read_text()),{**self.facts,'file':filename})
        self.assertEqual(json.loads((self.folder/'manifest.json').read_text())['results']['media']['file'],filename)
        self.assertIn('文件：'+filename,(self.folder/'media-info.txt').read_text())
        self.assertEqual(self.run_migration()['renamed'],0)

    def test_collision_leaves_both_files_and_records_untouched(self):
        target=self.folder/'测试标题 [BV1Ss411o7Fb].mp4';target.write_bytes(b'user-file')
        result=self.run_migration();self.assertEqual(result['renamed'],0)
        self.assertEqual(result['skipped'],1);self.assertEqual(target.read_bytes(),b'user-file')
        self.assertEqual(self.store.get(self.tid)['results']['media']['file'],'video.mp4')

    def test_metadata_failure_rolls_back_links_and_database(self):
        from app.rename_media import atomic
        calls=[0]
        def fail_once(path,data):
            calls[0]+=1
            if calls[0]==2:raise OSError('injected')
            return atomic(path,data)
        with patch('app.rename_media.atomic',side_effect=fail_once):
            with self.assertRaises(OSError):self.run_migration()
        self.assertTrue((self.folder/'video.mp4').exists())
        self.assertFalse((self.folder/'测试标题 [BV1Ss411o7Fb].mp4').exists())
        self.assertEqual(json.loads((self.folder/'media-info.json').read_text()),self.facts)
        self.assertEqual(self.store.get(self.tid)['results']['media']['file'],'video.mp4')

    def test_active_queue_stops_before_modification(self):
        self.store.update(self.tid,status='queued')
        with self.assertRaises(ValueError):self.run_migration()
        self.assertTrue((self.folder/'video.mp4').exists())

    def test_multipart_manifest_identifies_correct_directory_and_index(self):
        part=self.folder/'P002_第二集';part.mkdir()
        (self.folder/'video.mp4').rename(part/'video.mp4')
        self.store.update(self.tid,results=json.dumps({'mediaP2':{'file':'video.mp4','status':'ok'}}))
        (self.folder/'manifest.json').write_text(json.dumps({'title':'测试标题','bvid':'BV1Ss411o7Fb',
            'pages':[{'page':2,'part':'第二集','dir':part.name,'file':'video.mp4'}],
            'results':{'mediaP2':{'file':'video.mp4'}}}))
        self.assertEqual(self.run_migration()['renamed'],1)
        name=self.store.get(self.tid)['results']['mediaP2']['file']
        self.assertEqual(name,'测试标题 - P002 第二集 [BV1Ss411o7Fb].mp4')
        self.assertTrue((part/name).is_file())
        self.assertEqual(json.loads((self.folder/'manifest.json').read_text())['pages'][0]['file'],name)
