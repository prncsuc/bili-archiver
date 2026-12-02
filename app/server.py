"""网页服务：扫码登录、提交任务、查看进度、浏览和下载成果。只用标准库。"""
import base64
import hmac
import json
import mimetypes
import os
import re
import select
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'vendor'))
import segno  # noqa: E402

from .updater import activate  # noqa: E402

# 在任何地方导入 yt_dlp 之前，先启用 /data/pylib 里自动更新过的版本
activate(os.environ.get('BA_DATA_DIR', str(Path.cwd()/'data')))

from .bili import Client  # noqa: E402
from .events import Events  # noqa: E402
from .ninja import Ninja  # noqa: E402
from .store import Store  # noqa: E402
from .worker import ALL, Worker  # noqa: E402
from .version import VERSION, RELEASE_NAME  # noqa: E402
from .preview import Previews, Resolver, PreviewError  # noqa: E402
from .task_files import remove_task_files, TaskFilesError  # noqa: E402
from .file_labels import file_role, finished_videos  # noqa: E402
from .playback import Playback, PlaybackError  # noqa: E402
from .duplicates import VideoSubmissions
from .prepared_preview import available as prepared_preview

DATA = Path(os.environ.get('BA_DATA_DIR', str(Path.cwd()/'data')))
USER = os.environ.get('BA_WEB_USER', 'me')
PASSWORD = os.environ.get('BA_WEB_PASSWORD', '')
PORT = int(os.environ.get('BA_PORT', '8791'))
HOST = os.environ.get('BA_HOST', '127.0.0.1')

DATA.mkdir(parents=True, exist_ok=True)
from .settings import Settings, SettingsError  # noqa: E402
SETTINGS = Settings(DATA, os.environ)
DOWN = SETTINGS.download_dir()
try:
    DOWN.mkdir(parents=True, exist_ok=True)
except OSError:
    pass
events = Events(os.environ.get('BA_EVENTS_FILE') or (DATA / 'events.json'))


def glog(msg):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), msg, flush=True)


from .connections import Connections
connections = Connections(DATA)
ninja = Ninja(os.environ.get('BA_NINJA_API', ''), os.environ.get('BA_NINJA_TOKEN', ''),
              connections.snapshot()['proxy_url'], int(os.environ.get('BA_NINJA_IDLE_STOP', '300')), glog)
ninja.configure_selection(SETTINGS, DATA / 'proxy-node-history.json')
updater = None
youtube = None
if os.environ.get('BA_YOUTUBE', '1') != '0':
    from .youtube import YouTube  # noqa: E402
    youtube = YouTube(DATA, ninja, SETTINGS, glog)
    if os.environ.get('BA_AUTO_UPDATE', '1') != '0':
        from .updater import Updater  # noqa: E402
        updater = Updater(DATA, events, glog, int(os.environ.get('BA_UPDATE_HOURS', '12')),
                          os.environ.get('BA_PIP_INDEX') or None)
cookie_file = DATA / 'bili-cookies.txt'
client = Client(cookie_file)
from .social import Social
social={p:Social(p,DATA,ninja,SETTINGS,glog) for p in ('twitter','tiktok','douyin')}
if not updater and os.environ.get('BA_AUTO_UPDATE','1')!='0':
    from .updater import Updater
    updater=Updater(DATA,events,glog,int(os.environ.get('BA_UPDATE_HOURS','12')),os.environ.get('BA_PIP_INDEX') or None)
store = Store(DATA / 'tasks.sqlite')
worker = Worker(store, client, DOWN, SETTINGS, youtube, events, updater,social)
from .support import Support
worker.recovery = Support(store, events, connections)
previews = Previews(Resolver(client, youtube, SETTINGS,social))
from .collections import Collections,Enumerator,CollectionError
from .archives import Archives
from .reading import read_task, markdown
collections=Collections(Enumerator(client,youtube))
playback = Playback(DATA / 'preview-cache', lambda path: in_roots(path), worker.local_budget)
login_state = {'key': None, 'url': None, 'status': None, 'msg': '', 'ts': 0}
INDEX = (Path(__file__).parent / 'index.html').read_text(encoding='utf-8')
UI_VERSION = VERSION
UI_ASSETS = {
    '/assets/ui.css': ('ui.css', 'text/css; charset=utf-8'),
    '/assets/ui.js': ('ui.js', 'application/javascript; charset=utf-8'),
    '/assets/playback.js': ('playback.js', 'application/javascript; charset=utf-8'),
    '/assets/library.js': ('library.js', 'application/javascript; charset=utf-8'),
    '/assets/connections.js': ('connections.js', 'application/javascript; charset=utf-8'),
    '/assets/hls.light.min.js': ('vendor/hls.light.min.js', 'application/javascript; charset=utf-8'),
}


class H(BaseHTTPRequestHandler):
    server_version = 'bili-archiver'

    def log_message(self, *a):
        pass

    def auth(self):
        if not PASSWORD:
            # Loopback desktop mode must not accept DNS-rebinding hostnames.
            try:host=urllib.parse.urlsplit('//'+self.headers.get('Host','')).hostname
            except ValueError:host=None
            if HOST in ('127.0.0.1','::1','localhost') and host not in ('127.0.0.1','::1','localhost'):
                self.send({'error':'本机模式只允许 localhost 访问'},code=403)
                return False
            return True
        h = self.headers.get('Authorization', '')
        if h.startswith('Basic '):
            try:
                u, _, p = base64.b64decode(h[6:]).decode().partition(':')
                if hmac.compare_digest(u.encode(), USER.encode()) and \
                        hmac.compare_digest(p.encode(), PASSWORD.encode()):
                    return True
            except ValueError:
                pass
        self.send_response(401)
        self.send_header('WWW-Authenticate', 'Basic realm="bili-archiver"')
        self.end_headers()
        return False

    def send(self, body, ctype='application/json; charset=utf-8', code=200, disposition=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if disposition:self.send_header('Content-Disposition',disposition)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            self.handle_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except PlaybackError as e:
            self.playback_error(e)
        except Exception as e:  # noqa: BLE001
            try:
                self.send({'error': f'请求失败：{e}'}, code=502)
            except OSError:
                pass

    def handle_get(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == '/health':
            return self.send({'ok': True, 'ui_version': UI_VERSION, 'version': VERSION})
        if not self.auth():
            return
        q = urllib.parse.parse_qs(u.query)
        if u.path == '/':
            return self.send(INDEX.encode(), 'text/html; charset=utf-8')
        if u.path in UI_ASSETS:
            filename, content_type = UI_ASSETS[u.path]
            return self.send((Path(__file__).parent / filename).read_bytes(), content_type)
        if u.path.startswith('/api/playback/'):
            match = re.fullmatch(r'/api/playback/([a-f0-9]{32})/(index\.m3u8|\d{1,6}\.ts)', u.path)
            if not match:
                return self.send({'error': '预览地址不存在'}, code=404)
            token, resource = match.groups()
            if resource == 'index.m3u8':
                return self.send(playback.playlist(token), 'application/vnd.apple.mpegurl')
            def disconnected():
                readable, _, _ = select.select([self.connection], [], [], 0)
                return bool(readable) and not self.connection.recv(1, socket.MSG_PEEK | getattr(socket,'MSG_DONTWAIT',0))
            revision = q.get('r', [None])[0]
            if revision is not None:
                if not revision.isascii() or not revision.isdigit() or len(revision) > 10:
                    raise PlaybackError('预览跳转序号无效')
                revision = int(revision)
            return self.send(playback.segment(token, int(resource[:-3]), disconnected, revision), 'video/mp2t')
        if u.path == '/api/account':
            return self.send(client.nav())
        if u.path == '/api/login/qr':
            url, key = client.qr_generate()
            login_state.update(key=key, url=url, status='waiting', msg='等待扫码', ts=time.time())
            qr = segno.make(url, error='m')
            return self.send({'png': qr.png_data_uri(scale=8, border=4), 'url': url})
        if u.path == '/api/login/poll':
            if not login_state['key']:
                return self.send({'status': 'none'})
            st, msg = client.qr_poll(login_state['key'])
            login_state.update(status=st, msg=msg)
            if st in ('ok', 'expired'):
                login_state['key'] = None
            acct = client.nav() if st == 'ok' else None
            if acct and acct.get('vip'):
                events.clear('bili-login', 'B 站大会员已重新登录')
            return self.send({'status': st, 'msg': msg, 'account': acct})
        if u.path == '/api/status':
            return self.send(status())
        if u.path == '/api/tasks':
            if q.get('paged')==['1']:
                try:
                    result=store.page(int(q.get('page',['1'])[0]),int(q.get('size',['20'])[0]),
                        q.get('state',['all'])[0],q.get('q',[''])[0],q.get('anchor',[None])[0])
                except (ValueError,TypeError):return self.send({'error':'分页或筛选参数不正确'},code=400)
                for task in result['items']:
                    receipt=worker.recovery.receipt(task.get('recovery_id'))
                    task['hermes_state']=receipt.get('state') if receipt else None
                return self.send(result)
            return self.send(store.list())
        if u.path == '/api/queues':
            return self.send(worker.concurrency_status())
        if u.path == '/api/connections':
            return self.send(connections.public())
        if u.path == '/api/archives':
            return self.send({'sources':archives.list()})
        match=re.fullmatch(r'/api/archives/([0-9]{1,15})',u.path)
        if match:
            try:return self.send(archives.get(int(match[1]),int(q.get('page',['1'])[0]),q.get('view',['all'])[0]))
            except (ValueError,TypeError) as exc:return self.send({'error':str(exc)},code=400)
        match=re.fullmatch(r'/api/tasks/([0-9]{1,15})/reading',u.path)
        if match:
            task=store.get(int(match[1]))
            if not task or task['status'] not in ('done','partial'):
                return self.send({'error':'没有可读取的已完成资料'},code=404)
            files=list_files(task.get('folder'))
            try:
                result=read_task(files,finished_videos(task,files),q.get('track',[None])[0])
                if q.get('format')==['markdown']:
                    if not result['paragraphs']:raise ValueError('没有可导出的字幕内容')
                    title=task.get('title') or '字幕阅读稿'
                    name=re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', '_', title).strip(' .')[:75] or '字幕阅读稿'
                    return self.send(markdown(title,result['paragraphs']).encode(), 'text/markdown; charset=utf-8',
                                     disposition="attachment; filename=transcript.md; filename*=UTF-8''"+urllib.parse.quote(name+'.md',safe=''))
                return self.send(result)
            except (OSError,ValueError) as exc:
                return self.send({'error':str(exc) if isinstance(exc,ValueError) else '字幕文件已移动或无法读取'},code=400)
        if u.path.startswith('/api/repairs/'):
            repair=store.repair_state(u.path.rsplit('/',1)[-1])
            return self.send(repair if repair else {'error':'not found'},code=200 if repair else 404)
        if u.path.startswith('/api/previews/'):
            try:
                return self.send(previews.get(u.path.rsplit('/', 1)[-1]))
            except PreviewError as e:
                return self.send({'error': str(e)}, code=410)
        if u.path.startswith('/api/collections/'):
            try:return self.send(collections.get(u.path.rsplit('/',1)[-1],int(q.get('page',['1'])[0]),q.get('q',[''])[0]))
            except (CollectionError,ValueError) as exc:return self.send({'error':str(exc)},code=400)
        if u.path.startswith('/api/tasks/') and u.path.endswith('/videos'):
            task = store.get(int(u.path.split('/')[3]))
            if not task:
                return self.send({'error': '任务不存在'}, code=404)
            return self.send({'files': finished_videos(task, list_files(task.get('folder')))})
        if u.path.startswith('/api/tasks/'):
            t = store.get(int(u.path.split('/')[3]))
            if not t:
                return self.send({'error': 'not found'}, code=404)
            t['logs'] = store.logs(t['id'])
            t['files'] = list_files(t.get('folder'))
            t['hermes_receipt'] = worker.recovery.receipt(t.get('recovery_id'))
            from .recovery import failure_policy
            if t['status'] in ('failed','partial'):
                order=store.repair_state(t.get('recovery_id')) if t.get('recovery_id') else None
                errors=[str(v.get('note') or '') for v in t['results'].values() if v.get('status')=='failed']
                t['failure_category']=(order or {}).get('category') or failure_policy([t.get('error') or '', *errors])['category']
            else:t['failure_category']=None
            return self.send(t)
        if u.path == '/files':
            return self.file(q.get('p', [''])[0], q.get('dl'))
        if u.path == '/api/settings':
            return self.send(SETTINGS.public())
        if u.path == '/api/dirs':
            try:
                return self.send(SETTINGS.list_dirs(q.get('path', [''])[0]))
            except SettingsError as e:
                return self.send({'error': str(e)}, code=400)
        return self.send({'error': 'not found'}, code=404)

    def do_POST(self):
        try:
            self.handle_post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except PlaybackError as e:
            self.playback_error(e)
        except (ValueError, TypeError):
            self.send({'error': '输入格式不正确'}, code=400)
        except OSError:
            self.send({'error': '保存失败，请检查目录权限和剩余空间后重试'}, code=500)

    def playback_error(self, error):
        # Closing/seeking the player aborts the segment socket before cancellation
        # reaches this handler. There is no client left to receive the JSON error.
        try:
            self.send({'error': str(error)}, code=error.code)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def handle_post(self):
        if not self.auth():
            return
        origin = self.headers.get('Origin')
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
            return self.send({'error': '来源不匹配'}, code=403)
        p = urllib.parse.urlparse(self.path).path
        if p == '/api/connections':
            changes=self.body()
            # Keep proxy choice stable until all current leases finish.
            with ninja.lock:
                if isinstance(changes,dict) and 'proxy_url' in changes and ninja.users:
                    return self.send({'error':'仍有解析或下载使用代理，请等待任务空闲'},code=409)
                try:result=connections.update(changes)
                except ValueError as exc:return self.send({'error':str(exc)},code=400)
                ninja.proxy=connections.snapshot()['proxy_url']
            return self.send(result)
        match=re.fullmatch(r'/api/repairs/(task-\d+-[a-f0-9]{16})/(receipt|send)',p)
        if match:
            body=self.body()
            try:
                if match[2]=='send':
                    worker.recovery.retry_delivery(match[1]);return self.send({'ok':True})
                return self.send(worker.recovery.save_receipt(match[1],body.get('state'),body.get('summary','')))
            except ValueError as exc:return self.send({'error':str(exc)},code=400)
        if p=='/api/archives':
            try:return self.send(archives.save(self.body()),code=201)
            except CollectionError as exc:return self.send({'error':str(exc)},code=400)
        archive_action=re.fullmatch(r'/api/archives/([0-9]{1,15})/(settings|check|submit|retry|remove)',p)
        if archive_action:
            sid,action=int(archive_action[1]),archive_action[2]
            try:
                body=self.body()
                if not isinstance(body,dict):raise CollectionError('请求格式不正确')
                if action=='settings':return self.send(archives.save(body,sid))
                if action=='submit':
                    if not isinstance(body.get('ids'),list):raise CollectionError('请选择要下载的视频')
                    return self.send(archives.submit(sid,body['ids']))
                return self.send({'check':archives.request,'retry':archives.retry,'remove':archives.delete}[action](sid))
            except CollectionError as exc:return self.send({'error':str(exc)},code=400)
        if p.startswith('/api/playback/'):
            match = re.fullmatch(r'/api/playback/([a-f0-9]{32})/(heartbeat|stop|seek)', p)
            if not match:
                return self.send({'error': '预览地址不存在'}, code=404)
            token, action = match.groups()
            if action == 'stop':
                return self.send(playback.stop(token))
            body = self.body()
            if action == 'seek':
                if not isinstance(body, dict):
                    raise PlaybackError('预览跳转格式不正确')
                return self.send(playback.seek(token, body.get('position'), body.get('revision')))
            if not isinstance(body, dict) or type(body.get('active')) is not bool:
                return self.send({'error': '预览状态格式不正确'}, code=400)
            return self.send(playback.touch(token, body['active'], body.get('revision')))
        match = re.fullmatch(r'/api/tasks/(\d+)/playback', p)
        if match:
            task = store.get(int(match[1]))
            if not task:
                return self.send({'error': '任务不存在'}, code=404)
            body = self.body()
            if not isinstance(body, dict) or not isinstance(body.get('path'), str):
                return self.send({'error': '请选择要预览的成品视频'}, code=400)
            files = finished_videos(task, list_files(task.get('folder')))
            file = next((f for f in files if f['path'] == body['path']), None)
            if not file:
                return self.send({'error': '没有找到此任务的成品视频，文件可能已移动或删除'}, code=404)
            prepared=prepared_preview(file['path'])
            if prepared and in_roots(prepared):
                return self.send({'mode':'prepared','url':'/files?'+urllib.parse.urlencode({'p':str(prepared)}),
                                  'volume':SETTINGS.get('preview_volume',0)})
            return self.send({**playback.create(file['path']), 'volume': SETTINGS.get('preview_volume', 0)})
        if p=='/api/collections':
            try:
                body=self.body()
                if not isinstance(body,dict):raise CollectionError('列表请求格式不正确')
                return self.send(collections.start(body.get('url','')),code=202)
            except CollectionError as exc:return self.send({'error':str(exc)},code=400)
        if p.startswith('/api/collections/') and p.endswith('/cancel'):
            try:collections.cancel(p.split('/')[3]);return self.send({'ok':True})
            except CollectionError as exc:return self.send({'error':str(exc)},code=400)
        if p.startswith('/api/collections/') and p.endswith('/resume'):
            try:collections.resume(p.split('/')[3]);return self.send({'ok':True})
            except CollectionError as exc:return self.send({'error':str(exc)},code=400)
        if p == '/api/previews':
            b = self.body()
            if not isinstance(b, dict):
                raise ValueError('Expected an object')
            try:
                return self.send(previews.start(b.get('urls')), code=202)
            except PreviewError as e:
                return self.send({'error': str(e)}, code=400)
        if p == '/api/tasks':
            b = self.body()
            if not isinstance(b, dict):
                raise ValueError('Expected an object')
            urls = [x.strip() for x in str(b.get('urls', '')).splitlines() if x.strip()]
            if not b.get('preview_id') and not b.get('collection_id') and (not urls or len(urls) > 50):
                return self.send({'error': '请提交 1–50 条链接'}, code=400)
            requested = b.get('items', SETTINGS.get('items') or ALL)
            if not isinstance(requested, list) or not requested or any(i not in ALL for i in requested):
                return self.send({'error': '请至少选择一种有效的保存内容'}, code=400)
            items = list(dict.fromkeys(requested))
            opts = {'items': items, 'codec': b.get('codec') or None,
                    'allow_lower': bool(b.get('allow_lower')),
                    'comment_limit': b.get('comment_limit') or None}
            if opts['codec'] not in (None, 'auto', 'avc', 'hev', 'vp09', 'av01'):
                return self.send({'error': '编码选项不正确'}, code=400)
            if b.get('download_dir'):
                try:
                    opts['download_dir'] = str(SETTINGS.check_dir(b['download_dir']))
                except SettingsError as e:
                    return self.send({'error': str(e)}, code=400)
            if b.get('collection_id'):
                try:
                    if not isinstance(b['collection_id'],str):raise CollectionError('列表 ID 格式不正确')
                    selection=b.get('collection_selection')
                    if not isinstance(selection,dict):raise CollectionError('请选择列表中的视频')
                    result=collections.confirm(b['collection_id'],selection,opts,submissions)
                except CollectionError as exc:return self.send({'error':str(exc)},code=409)
            elif b.get('preview_id'):
                if not isinstance(b['preview_id'],str):
                    raise ValueError('Expected preview id')
                try:
                    result = previews.confirm(b['preview_id'], b.get('selections'), opts, submissions)
                except PreviewError as e:
                    return self.send({'error': str(e)}, code=409)
            else:
                # Retain the existing automation API. The web UI always uses preview receipts.
                from .preview import source_link
                try:
                    validated=[source_link(url) for url in urls]
                    if any(site in social for site,url in validated) and not set(items)&{'video','audio','cover','meta'}:
                        raise ValueError('新平台仅接入视频、音频、封面和简介')
                    urls=[]
                    for site,url in validated:
                        if site=='bili' and (url.startswith('https://b23.tv/') or re.search(r'(?:^|/video/)av\d+',url)):
                            from .bili import BiliError
                            try:bvid,page=client.fork().resolve(url)
                            except (BiliError, OSError):return self.send({'error':'无法确认B站视频与分P，请稍后重试'},code=502)
                            url=f'https://www.bilibili.com/video/{bvid}/'+(f'?p={page}' if page else '')
                        urls.append(url)
                except ValueError as exc:return self.send({'error':str(exc)},code=400)
                result = submissions.add_many([(url, opts) for url in urls])
            return self.send(result)
        if p == '/api/tasks/existing':
            from .preview import source_link
            b = self.body()
            if not isinstance(b, dict) or not isinstance(b.get('entries'),list) or len(b['entries'])>50:
                raise ValueError('invalid batch')
            items=b.get('items',['video'])
            if not isinstance(items,list) or any(i not in ALL for i in items):raise ValueError('invalid items')
            jobs=[]
            for entry in b['entries']:
                if not isinstance(entry,dict) or not isinstance(entry.get('url'),str) or not isinstance(entry.get('id',''),str):
                    raise ValueError('invalid entry')
                site,url=source_link(entry['url'])
                pages=entry.get('pages')
                if pages is not None and (not isinstance(pages,list) or any(type(i) is not int or i<=0 for i in pages)):
                    raise ValueError('invalid pages')
                jobs.append((url, {'pages':pages, 'items':items, 'preview':{'id':entry.get('id')}}))
            result=submissions.check(jobs)
            return self.send({k:result[k] for k in ('duplicates','fully_covered')})
        if p == '/api/settings':
            try:
                return self.send(SETTINGS.update(self.body()))
            except SettingsError as e:
                return self.send({'error': str(e)}, code=400)
        if p == '/api/dirs/create':
            b = self.body()
            parent, name = str(b.get('parent', '')), str(b.get('name', '')).strip()
            if not name or any(x in name for x in '/\\:') or name in ('.', '..'):
                return self.send({'error': '文件夹名不合法'}, code=400)
            try:
                SETTINGS.check_dir(str(Path(parent) / name))
                return self.send(SETTINGS.list_dirs(parent))
            except SettingsError as e:
                return self.send({'error': str(e)}, code=400)
        if p in ('/api/tasks/cleanup/preview', '/api/tasks/cleanup'):
            options = self.body()
            if not isinstance(options, dict):
                raise ValueError('Expected an object')
            try:
                result = store.cleanup_finished(options.get('days'), execute=p.endswith('/cleanup'),
                                                cutoff=options.get('cutoff'), anchor=options.get('anchor'))
            except ValueError as exc:
                return self.send({'error': str(exc)}, code=400)
            return self.send(result)
        if p.startswith('/api/tasks/') and p.endswith('/cancel'):
            store.request_cancel(int(p.split('/')[3]))
            return self.send({'ok': True})
        if p.startswith('/api/tasks/') and p.endswith('/retry'):
            options=self.body()
            if not isinstance(options,dict):raise ValueError('Expected an object')
            if not store.requeue(int(p.split('/')[3]),from_hermes=options.get('from_hermes') is True,
                                 recovery_id=options.get('recovery_id')):
                return self.send({'error': '仅失败、部分失败或已取消的任务可以重试'}, code=409)
            return self.send({'ok': True})
        if p.startswith('/api/tasks/') and p.endswith('/delete'):
            options = self.body()
            if not isinstance(options, dict) or type(options.get('delete_files', False)) is not bool:
                return self.send({'error': 'delete_files 必须是布尔值'}, code=400)
            delete_files = options.get('delete_files', False)
            cleanup = (lambda task, tasks: remove_task_files(task, tasks, SETTINGS, DOWN, DATA)) if delete_files else None
            try:
                removed = store.delete_finished(int(p.split('/')[3]), cleanup=cleanup)
            except TaskFilesError as exc:
                return self.send({'error': str(exc)}, code=409)
            except OSError:
                return self.send({'error': '文件删除未完成，任务记录已保留。部分文件可能已删除，请检查目录权限或存储连接后重试'}, code=500)
            if not removed:
                return self.send({'error': '任务不存在或仍在运行，请先取消'}, code=409)
            return self.send({'ok': True, 'files_deleted': delete_files})
        if p == '/api/logout':
            client.logout()
            return self.send({'ok': True})
        if p == '/api/youtube/cookies':
            if not youtube:
                return self.send({'error': '没有启用 YouTube'}, code=400)
            text = str(self.body().get('text', ''))
            if len(text) > 2_000_000:
                return self.send({'error': '文件太大'}, code=400)
            try:
                youtube.save_cookies(text)
            except Exception as e:  # noqa: BLE001
                return self.send({'error': str(e)}, code=400)
            events.clear('youtube-login', 'YouTube Cookie 已更新')
            return self.send({'ok': True})
        if p.startswith('/api/platforms/'):
            parts=p.strip('/').split('/')
            if len(parts)!=4 or parts[2] not in social or parts[3] not in ('cookies','logout'):
                return self.send({'error':'平台或操作不支持'},code=404)
            adapter=social[parts[2]]
            if parts[3]=='cookies':
                text=str(self.body().get('text',''))
                if len(text)>2_000_000:return self.send({'error':'Cookie 文件超过 2 MB'},code=400)
                try:adapter.save_cookies(text)
                except Exception as exc:
                    from .bili import BiliError
                    return self.send({'error':str(exc) if isinstance(exc,(ValueError,BiliError)) else 'Cookie 文件格式或域名不正确'},code=400)
            else:adapter.clear_cookies()
            return self.send({'ok':True})
        if p == '/api/youtube/logout':
            if youtube:
                youtube.clear_cookies()
            return self.send({'ok': True})
        if p == '/api/kernel/check':
            if not updater:
                return self.send({'error': '没有启用内核自动更新'}, code=400)
            threading.Thread(target=updater.check, daemon=True).start()
            return self.send({'ok': True})
        return self.send({'error': 'not found'}, code=404)

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 3_000_000:
            raise ValueError('too large')
        return json.loads(self.rfile.read(n) or b'{}')

    def file(self, rel, dl):
        path = task_folder(rel)
        path = path.resolve() if path else None
        if not path or not in_roots(path) or not path.is_file():
            return self.send({'error': 'not found'}, code=404)
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get('Range')
        if rng and rng.startswith('bytes=') and ',' not in rng:
            a, _, b = rng[6:].partition('-')
            try:
                if a:
                    start, end = int(a), (min(int(b), size - 1) if b else size - 1)
                else:
                    start, end = max(0, size - int(b)), size - 1
            except ValueError:
                rng = None
            if rng and (start > end or start >= size):
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.end_headers()
                return
        else:
            rng = None
        ctype = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        if path.suffix in ('.srt', '.ass', '.txt', '.csv', '.json', '.xml'):
            ctype = 'text/plain; charset=utf-8'
        self.send_response(206 if rng else 200)
        self.send_header('Content-Type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; img-src * data:; media-src 'self'")
        self.send_header('Content-Length', str(end - start + 1))
        if rng:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        if dl:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(path.name))
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


def task_folder(folder):
    """任务的文件夹。新任务存绝对路径；旧任务存的是相对默认目录的路径。"""
    if not folder:
        return None
    p = Path(folder)
    return p if p.is_absolute() else DOWN / p


def in_roots(path):
    real = Path(path).resolve()
    return any(r == real or r in real.parents for r in SETTINGS.roots)


def list_files(folder):
    base = task_folder(folder)
    if not base or not base.exists() or not in_roots(base):
        return []
    files = []
    for p in sorted(base.rglob('*')):
        if not p.is_file() or any(part.startswith('.') for part in p.relative_to(base).parts) or not in_roots(p):
            continue
        entry = {'path': str(p), 'name': str(p.relative_to(base)), 'size': p.stat().st_size,
                 **file_role(str(p.relative_to(base)))}
        if p.suffix.lower() in ('.mp4','.mkv','.webm'):
            info_file = p.parent/'media-info.json'
            try:
                if in_roots(info_file) and info_file.stat().st_size < 100000:
                    info = json.loads(info_file.read_text(encoding='utf-8'))
                    if info.get('file') == p.name:
                        entry['media'] = {k: info.get(k) for k in
                                          ('width','height','fps','codec_name','subtitles','duration_seconds')}
            except (OSError, ValueError, TypeError):
                pass
        files.append(entry)
    return files


def duplicate_files(row):
    # A failed subtitle need not invalidate a separately successful media file.
    if row['status']=='partial' and not any(k.startswith('media') and v.get('status')=='ok' and v.get('file') for k,v in row['results'].items()):
        return []
    return finished_videos({**row, 'status':'done'}, list_files(row.get('folder')))


def archive_pages(row):
    folder = task_folder(row.get('folder'))
    if folder and row.get('bvid') and row.get('platform')=='bili':
        path = folder/'metadata.json'
        try:
            if in_roots(path) and path.stat().st_size < 4_000_000:
                meta=json.loads(path.read_text(encoding='utf-8'))
                if meta.get('bvid')==row['bvid'] and isinstance(meta.get('pages'),list):
                    pages=[p['page'] for p in meta['pages']]
                    if pages and all(type(p) is int and p>0 for p in pages):return pages
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
    return None


submissions=VideoSubmissions(store,duplicate_files,archive_pages)
def archive_idle():
    queues=worker.concurrency_status()
    return not (updater and updater.pending_restart) and not any(
        q.get('active') or q.get('waiting') for q in (*queues['platforms'].values(),queues['local'],queues.get('preparing',{}))
    ) and not queues.get('waiting_folder')


archives=Archives(store,lambda source:collections.enumerator(source),submissions,idle=archive_idle)


def status():
    from .updater import installed_version
    out = {'bili': client.nav(), 'events': events.snapshot().get('open', {}),
           'youtube': None, 'kernel': None, 'ninja': None, 'ui_version': UI_VERSION,
           'version': VERSION, 'release_name': RELEASE_NAME}
    out['downloads'] = worker.concurrency_status()
    out['recovery'] = worker.recovery.status()
    out['platforms']={p:{'cookies':a.has_cookies(),'state':'trial','label':a.label} for p,a in social.items()}
    if youtube:
        out['youtube'] = {'cookies': youtube.has_cookies(), 'pot': bool(SETTINGS.get('pot_url'))}
    if youtube or social:out['kernel'] = updater.status() if updater else {'running': installed_version()}
    if ninja.configured:
        n = {'proxy': urllib.parse.urlsplit(ninja.proxy)._replace(netloc=urllib.parse.urlsplit(ninja.proxy).hostname
                                                                  + (f':{urllib.parse.urlsplit(ninja.proxy).port}'
                                                                     if urllib.parse.urlsplit(ninja.proxy).port else '')
                                                                  ).geturl(),
              'auto': ninja.controllable, 'started_by_us': ninja.started_by_us,
              'selection': ninja.selection_status()}
        try:
            n['running'] = ninja.running() if ninja.controllable else None
        except Exception as e:  # noqa: BLE001
            n['error'] = str(e)
        out['ninja'] = n
    return out


def main():
    if not PASSWORD and HOST not in ('127.0.0.1','::1','localhost'):
        raise SystemExit('请设置 BA_WEB_PASSWORD 后启动')
    srv = ThreadingHTTPServer((HOST, PORT), H)
    worker.start()
    archives.start()
    worker.recovery.start()
    if updater:
        updater.start()
    print(f'bili-archiver 已启动：http://{HOST}:{PORT}', flush=True)
    try:srv.serve_forever()
    finally:
        worker.stop_event.set();worker.recovery.stop_event.set();srv.server_close()


_ = threading

if __name__ == '__main__':
    main()
