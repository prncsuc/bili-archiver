"""Exercise actual yt-dlp + FFmpeg against a local HTTP server, including stale 403 URLs."""
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock

from app.events import Events
from app.worker import Worker
from app.scheduler import LocalWork
from app.youtube import YouTube, probe
from app.yt_task import _media


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class MediaPipelineTest(unittest.TestCase):
    def test_social_combined_video_and_silent_clip_use_real_download_pipeline(self):
        from app.social import Social,social_plan
        from app.store import Store
        from app.worker import Task
        from app.scheduler import run_inline
        try:import yt_dlp
        except ImportError:self.skipTest('yt-dlp required')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'data';data.mkdir()
            subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','color=c=blue:s=128x72:r=30',
                '-f','lavfi','-i','sine=sample_rate=48000','-t','1','-c:v','libx264','-threads','1','-c:a','aac',str(root/'combined.mp4')],check=True)
            subprocess.run(['ffmpeg','-y','-v','error','-i',str(root/'combined.mp4'),'-map','0:v:0','-c','copy',str(root/'silent.mp4')],check=True)
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*a):pass
                def do_GET(self):
                    body=(root/self.path.lstrip('/')).read_bytes()
                    self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            store=Store(data/'tasks.sqlite')
            try:
                for site,clip,url,expected_audio in [('twitter','combined','https://x.com/u/status/123',True),
                    ('tiktok','silent','https://www.tiktok.com/@u/video/123',False),
                    ('douyin','combined','https://www.douyin.com/video/123',True)]:
                    with self.subTest(site=site):
                        client=Social(site,data,Mock(),{})
                        info={'id':'123','title':'fixture','uploader':'fixture','_ba_site':site,'webpage_url':url,
                              'extractor':'generic','extractor_key':'Generic','duration':1,
                              'formats':[{'format_id':'v','url':f'http://127.0.0.1:{server.server_port}/{clip}.mp4',
                              'width':128,'height':72,'fps':30,'vcodec':'avc1','acodec':'unknown','ext':'mp4','protocol':'http'}]}
                        client.resolve=Mock(return_value=(info,False,''))
                        worker=Worker(store,Mock(),root,{},events=Events(None),social={site:client})
                        tid=store.add(url,{'items':['video','audio','meta','comment']});row=store.next_task(site)
                        task=Task(store,row);task.staged=True
                        run_inline(social_plan(worker,task,url,row['options'],set(row['options']['items'])))
                        result=store.get(tid);media=result['results']['media']
                        self.assertEqual(media['status'],'ok');self.assertEqual(media['has_audio'],expected_audio)
                        self.assertTrue((Path(result['folder'])/media['file']).is_file())
                        self.assertEqual(media['file'],'fixture [123].mp4')
                        self.assertIn('暂未接入',result['results']['comment']['note'])
                        client.ninja.release.assert_not_called()
            finally:store.db.close();server.shutdown();server.server_close();thread.join(3)

    def test_stale_403_stream_is_reextracted_and_muxed_without_quality_loss(self):
        try:
            import yt_dlp
        except ImportError:
            self.skipTest('yt-dlp required')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','color=c=green:s=128x72:r=30',
                            '-t','1','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(root/'v.mp4')],check=True)
            subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','sine=frequency=440:sample_rate=48000',
                            '-t','1','-c:a','aac',str(root/'a.m4a')],check=True)
            calls=[]
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*args):pass
                def do_GET(self):
                    calls.append(self.path)
                    if self.path not in ('/v.mp4','/a.m4a'):
                        self.send_error(403);return
                    b=(root/self.path[1:]).read_bytes()
                    self.send_response(200);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
            server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}'
                formats=[{'format_id':'v','url':url+'/expired','ext':'mp4','width':128,'height':72,
                          'fps':30,'vcodec':'avc1.64001e','acodec':'none','protocol':'http','dynamic_range':'SDR'},
                         {'format_id':'a','url':url+'/a.m4a','ext':'m4a','vcodec':'none','acodec':'mp4a.40.2',
                          'abr':128,'protocol':'http'}]
                info={'id':'fixture','title':'Local media fixture','extractor':'generic','extractor_key':'Generic',
                      'webpage_url':'https://www.youtube.com/watch?v=fixture1234','duration':1,'formats':formats}
                fresh=copy.deepcopy(info);fresh['formats'][0]['url']=url+'/v.mp4'
                data=root/'data';data.mkdir()
                yt=YouTube(data,Mock(),{})
                yt.extract=Mock(return_value=fresh)
                w=Worker(Mock(),Mock(),root,{},youtube=yt,events=Events(None))
                w.check=Mock()
                t=Mock();t.id=1;t.staged=True
                output=root/'output';output.mkdir()
                pending=_media(w,t,info,output,'',False,{},True,True)
                self.assertIsInstance(pending,LocalWork)
                self.assertFalse((output/'video.mp4').exists(),'成品不应在网络下载阶段生成')
                result=pending.fn()
                self.assertEqual((result['width'],result['height']), (128,72))
                self.assertAlmostEqual(result['fps'],30,places=1)
                self.assertTrue((output/result['audio']).is_file())
                self.assertTrue((output/result['file']).is_file())
                self.assertEqual(result['file'],'Local media fixture [fixture].mp4')
                self.assertEqual({s['codec_type'] for s in probe(output/result['file'])},{'video','audio'})
                self.assertIn('/expired',calls);self.assertIn('/v.mp4',calls)
                yt.extract.assert_called_once()
                self.assertEqual(info['formats'][0]['url'],url+'/expired')
                self.assertNotIn('requested_downloads',info)
            finally:
                server.shutdown();server.server_close();thread.join(5)


if __name__=='__main__':unittest.main()
