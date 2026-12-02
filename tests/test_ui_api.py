"""UI/API contract smoke checks in an isolated subprocess (no worker or external requests)."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from app.version import VERSION


class UiApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.downloads = root / '下载'
        cls.downloads.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith('BA_')}
        vendor = Path.home() / 'bili-dev/vendor'
        env.update(BA_DATA_DIR=str(root/'data'), BA_DOWNLOAD_DIR=str(cls.downloads),
                   BA_ALLOWED_ROOTS=str(cls.downloads), BA_WEB_USER='uitest',
                   BA_WEB_PASSWORD='isolated-test', BA_YOUTUBE='0', BA_AUTO_UPDATE='0')
        if vendor.exists():
            env['PYTHONPATH'] = str(vendor) + os.pathsep + env.get('PYTHONPATH', '')
        cls.env = env
        code = '''from app import server
from app.recovery import failure_policy
server.client.nav=lambda:{'login':False}
server.collections.enumerator=lambda source:iter([{'site':'bili','id':'BV1Ss411o7Fb','title':'batch fixture',
 'url':'https://www.bilibili.com/video/BV1Ss411o7Fb/','author':'fixture','duration':1}])
tid=server.store.add('https://youtu.be/aqz-KE-bpKQ',{'items':['video']})
server.store.next_task();server.store.finish(tid,'done')
tid=server.store.add('https://youtu.be/jNQXAC9IVRw',{'items':['video']})
server.store.next_task();server.store.fail_or_retry(tid,['需要重新登录'],failure_policy(['需要重新登录']))
tid=server.store.add('https://youtu.be/testfixture',{'items':['video']})
folder=server.DOWN/'api-fixture';folder.mkdir()
(folder/'成品.mp4').write_bytes(b'video-fixture')
(folder/'audio.webm').write_bytes(b'audio-fixture')
(folder/'cover.jpg').write_bytes(b'cover-fixture')
(folder/'comments').mkdir();(folder/'comments'/'comments.json').write_text('[]')
server.store.update(tid,status='done',folder=str(folder))
server.store.result(tid,'media',{'status':'ok','file':'成品.mp4'})
tid=server.store.add('https://youtu.be/oldfixture',{'items':['video']})
folder=server.DOWN/'old-api-fixture';folder.mkdir()
(folder/'video.mp4').write_bytes(b'keep-old-files')
server.store.update(tid,status='done',folder=str(folder),created=server.time.time()-40*86400,finished=server.time.time()-40*86400)
srv=server.ThreadingHTTPServer(('127.0.0.1',0),server.H)
print(srv.server_port,flush=True)
srv.serve_forever()
'''
        cls.proc = subprocess.Popen([sys.executable, '-u', '-c', code], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        port = cls.proc.stdout.readline().strip()
        if not port.isdigit():
            raise RuntimeError(cls.proc.stderr.read())
        cls.base = 'http://127.0.0.1:'+port
        cls.headers = {'Authorization': 'Basic '+base64.b64encode(b'uitest:isolated-test').decode(),
                       'Content-Type': 'application/json'}

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.communicate(timeout=10)
        cls.tmp.cleanup()

    def call(self, path, data=None, headers=None):
        req = urllib.request.Request(self.base+path,
                                     data=None if data is None else json.dumps(data).encode(),
                                     headers=headers if headers is not None else self.headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            try:
                return e.code, e.read(), e.headers
            finally:
                e.close()

    def test_version_and_auth(self):
        code, body, _ = self.call('/health', headers={})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['ui_version'], VERSION)
        self.assertEqual(self.call('/api/settings', headers={})[0], 401)
        self.assertEqual(self.call('/assets/ui.js', headers={})[0], 401)

    def test_assets_and_settings_navigation(self):
        _, body, _ = self.call('/')
        self.assertIn(b'data-route="settings"', body)
        code, js, headers = self.call('/assets/ui.js?v=20261112.1')
        self.assertEqual(code, 200)
        self.assertIn('javascript', headers['Content-Type'])
        self.assertIn(b'routeChanged', js)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIn(b'safe-area-inset-bottom', self.call('/assets/ui.css')[1])
        self.assertEqual(self.call('/assets/../settings.py')[0], 404)

    def test_settings_api_roundtrip_and_validation(self):
        target = str(self.downloads/'默认归档')
        code, data, _ = self.call('/api/settings', {'download_dir': target})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)['download_dir'], target)
        self.assertEqual(json.loads(self.call('/api/settings')[1])['download_dir'], target)
        code, data, _ = self.call('/api/settings', {'folder_youtube': '{title}'})
        self.assertEqual(code, 400)
        self.assertIn('{id}', json.loads(data)['error'])
        self.assertEqual(self.call('/api/settings', {'download_dir': '/etc'})[0], 400)

    def test_no_resources_does_not_create_task(self):
        before = json.loads(self.call('/api/tasks')[1])
        self.assertEqual(self.call('/api/tasks', {'urls': 'BV1Ss411o7Fb', 'items': []})[0], 400)
        self.assertEqual(json.loads(self.call('/api/tasks')[1]), before)

    def test_cleanup_preview_validation_and_no_file_deletion_option(self):
        before = json.loads(self.call('/api/tasks')[1])
        code, raw, _ = self.call('/api/tasks/cleanup/preview', {'days':30})
        self.assertEqual(code, 200)
        preview = json.loads(raw)
        self.assertFalse(preview['files_deleted'])
        self.assertEqual(preview['count'], 1)
        self.assertEqual(self.call('/api/tasks/cleanup', {'days':30})[0], 400)
        self.assertEqual(self.call('/api/tasks/cleanup/preview', {'days':'30'})[0], 400)
        code, raw, _ = self.call('/api/tasks/cleanup', {**preview, 'delete_files':True})
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(raw)['files_deleted'])
        self.assertEqual(json.loads(self.call('/api/tasks')[1]), [t for t in before if t['id']!=4])
        self.assertEqual((self.downloads/'old-api-fixture'/'video.mp4').read_bytes(), b'keep-old-files')

    def test_video_shortcut_uses_existing_files_and_labels(self):
        code, raw, _ = self.call('/api/tasks/1/videos')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)['files'], [])
        self.assertEqual(self.call('/api/tasks/999999/videos')[0], 404)
        files = json.loads(self.call('/api/tasks/3/videos')[1])['files']
        self.assertEqual([(f['name'],f['label']) for f in files], [('成品.mp4','视频')])
        code, body, headers = self.call('/files?dl=1&p='+urllib.parse.quote(files[0]['path']))
        self.assertEqual(code, 200)
        self.assertEqual(body, b'video-fixture')
        self.assertIn('attachment', headers['Content-Disposition'])
        detail = json.loads(self.call('/api/tasks/3')[1])
        self.assertEqual({f['name']:f['label'] for f in detail['files']},
                         {'成品.mp4':'视频','audio.webm':'音频','cover.jpg':'封面','comments/comments.json':'评论'})

    def test_files_and_origin_boundaries(self):
        self.assertEqual(self.call('/files?p=/etc/passwd')[0], 404)
        headers = {**self.headers, 'Origin': 'http://untrusted.example'}
        self.assertEqual(self.call('/api/settings', {'items': ['video']}, headers)[0], 403)

    def test_advisory_and_commit_reuse_same_existing_file(self):
        url='https://www.youtube.com/watch?v=testfixture'
        before=len(json.loads(self.call('/api/tasks')[1]))
        for endpoint,body in [('/api/tasks/existing',{'entries':[{'url':url}]}),('/api/tasks',{'urls':url,'items':['video']})]:
            code,raw,_=self.call(endpoint,body);self.assertEqual(code,200)
            result=json.loads(raw);self.assertEqual(result['fully_covered'],[0]);self.assertEqual(result['duplicates'][0]['id'],3)
            self.assertEqual(Path(result['duplicates'][0]['path']).name,'成品.mp4')
        self.assertEqual(result['created_ids'],[]);self.assertEqual(result['ids'],[3])
        self.assertEqual(len(json.loads(self.call('/api/tasks')[1])),before)

    def test_preview_auth_scope_volume_and_invalid_media(self):
        self.assertEqual(self.call('/assets/playback.js', headers={})[0], 401)
        self.assertEqual(self.call('/api/playback/'+'a'*32+'/index.m3u8', headers={})[0], 401)
        self.assertEqual(self.call('/api/tasks/3/playback', {'path':'/etc/passwd'})[0], 404)
        self.assertEqual(self.call('/api/tasks/3/playback', {'path':str(self.downloads/'api-fixture'/'audio.webm')})[0], 404)
        self.assertEqual(self.call('/api/tasks/3/playback', {'path':str(self.downloads/'api-fixture'/'成品.mp4')})[0], 422)
        self.assertEqual(self.call('/api/settings', {'preview_volume':25})[0], 200)
        self.assertEqual(json.loads(self.call('/api/settings')[1])['preview_volume'], 25)
        self.assertEqual(self.call('/api/settings', {'preview_volume':True})[0], 400)
        self.assertEqual(self.call('/api/playback/'+'a'*32+'/heartbeat', {'active':True})[0], 410)
        self.assertEqual(self.call('/api/playback/'+'a'*32+'/seek', {'position':10,'revision':1})[0], 410)
        self.assertEqual(self.call('/api/playback/'+'a'*32+'/seek', [10,1])[0], 400)
        self.assertEqual(self.call('/api/playback/'+'a'*32+'/0.ts?r=invalid')[0], 400)

    def test_preview_get_cancellation_does_not_write_to_closed_socket(self):
        self.check_preview_disconnect('GET')

    def test_preview_post_cancellation_does_not_write_to_closed_socket(self):
        self.check_preview_disconnect('POST')

    def check_preview_disconnect(self, method):
        code = '''from app import server
from app.playback import PlaybackError
from unittest.mock import Mock
handler=server.H.__new__(server.H)
for error in (BrokenPipeError,ConnectionResetError):
 handler.send=Mock(side_effect=error('closed by browser'))
 setattr(handler,'handle_'''+method.lower()+'''',Mock(side_effect=PlaybackError('预览已停止',410)))
 handler.do_'''+method+'''()
 handler.send.assert_called_once_with({'error':'预览已停止'},code=410)
'''
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-c', code],
                                    env={**self.env, 'BA_DATA_DIR':tmp}, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_independent_queue_settings_and_api(self):
        code,raw,_=self.call('/api/settings',{'concurrency_bili':1,'concurrency_youtube':3,'concurrency_local':2})
        self.assertEqual(code,200)
        settings=json.loads(raw)
        self.assertEqual((settings['concurrency_bili'],settings['concurrency_youtube'],settings['concurrency_local']),(1,3,2))
        code,raw,_=self.call('/api/queues')
        self.assertEqual(code,200)
        q=json.loads(raw)
        self.assertEqual(q['platforms']['bili']['limit'],1)
        self.assertEqual(q['platforms']['youtube']['limit'],3)
        self.assertEqual(q['local']['limit'],2)
        self.assertEqual(q['active'],0)

    def test_recovery_bridge_real_api_and_incident_guard(self):
        from app.repair_bridge import run
        from unittest.mock import patch
        task=json.loads(self.call('/api/tasks/2')[1])
        incident=task['recovery_id']
        port=self.base.rsplit(':',1)[1]
        with patch.dict(os.environ,{'BA_PORT':port,'BA_WEB_USER':'uitest','BA_WEB_PASSWORD':'isolated-test'}):
            self.assertEqual(run(incident,'inspect')['status'],'failed')
            self.assertIn('ffmpeg_available',run(incident,'diagnostics'))
            self.assertTrue(run(incident,'retry')['ok'])
            self.assertFalse(run(incident,'retry')['ok'])
        self.assertEqual(self.call('/api/tasks/1/retry',{})[0],409)
        self.assertEqual(self.call('/api/tasks/2/retry',{'from_hermes':True,'recovery_id':incident})[0],409)

    def test_auto_retry_settings_validate_and_persist(self):
        self.assertEqual(self.call('/api/settings',{'auto_retries':3})[0],200)
        self.assertEqual(json.loads(self.call('/api/settings')[1])['auto_retries'],3)
        self.assertEqual(self.call('/api/settings',{'auto_retries':4})[0],400)

    def test_task_pagination_and_platform_cookie_routes(self):
        code,raw,_=self.call('/api/tasks?paged=1&state=done&q=%231&size=20')
        self.assertEqual(code,200);data=json.loads(raw)
        self.assertEqual(data['total'],1);self.assertEqual(data['items'][0]['id'],1)
        self.assertEqual(self.call('/api/tasks?paged=1&size=999')[0],400)
        cookie='# Netscape HTTP Cookie File\n.douyin.com\tTRUE\t/\tTRUE\t0\tsessionid\tfixture\n'
        self.assertEqual(self.call('/api/platforms/douyin/cookies',{'text':cookie})[0],200)
        self.assertEqual(self.call('/api/platforms/twitter/cookies',{'text':cookie})[0],400)
        self.assertEqual(self.call('/api/platforms/douyin/logout',{})[0],200)

    def test_collection_api_confirm_is_idempotent(self):
        import time
        code,raw,_=self.call('/api/collections',{'url':'https://space.bilibili.com/123'})
        self.assertEqual(code,202);key=json.loads(raw)['id'];deadline=time.monotonic()+3
        while True:
            data=json.loads(self.call('/api/collections/'+key)[1])
            if data['state']=='ready':break
            if time.monotonic()>deadline:self.fail('collection timeout')
            time.sleep(.01)
        body={'collection_id':key,'collection_selection':{'all':True},'items':['video']}
        first=self.call('/api/tasks',body);second=self.call('/api/tasks',body)
        self.assertEqual(first[0],200);self.assertEqual(first[1],second[1])


if __name__ == '__main__':
    unittest.main()
