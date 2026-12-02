"""下载任务：视频（最高画质）、音频、字幕、弹幕、封面、评论、元数据。"""
import datetime as dt
import html
import json
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .bili import BiliError, Client
from .formats import danmaku_to_ass, subtitle_to_srt, subtitle_to_txt, comments_to_csv, comments_to_html
from .media_info import frame_rate, write_media_info
from .media_names import video_name
from .version import VERSION
from .download_errors import explain, safe_error, PartialMediaError
from .scheduler import PipelineScheduler, Stage, LocalWork, ClaimFolder, limits, platform_of, run_inline, PLATFORMS
from .recovery import failure_policy, RecoveryOutbox
from .local_budget import LocalBudget

ALL = ['video', 'audio', 'subtitle', 'danmaku', 'cover', 'comment', 'meta']


def safe(name, limit=80):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', '_', str(name)).strip(' .')
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',name):name='_'+name
    return (name[:limit].rstrip(' .') or 'untitled')


def _content_range(value):
    """Parse a byte Content-Range header, returning (start, end, total)."""
    m = re.fullmatch(r'\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*', str(value or ''), re.I)
    if not m:
        return None
    start, end = int(m.group(1)), int(m.group(2))
    total = None if m.group(3) == '*' else int(m.group(3))
    if end < start or (total is not None and total <= end):
        return None
    return start, end, total


def _content_range_total(value):
    """Parse the unsatisfied-range form, e.g. ``bytes */123``."""
    m = re.fullmatch(r'\s*bytes\s+\*/(\d+|\*)\s*', str(value or ''), re.I)
    return None if not m or m.group(1) == '*' else int(m.group(1))


class Task:
    def __init__(self, store, row):
        self.store, self.id = store, row['id']
        self.row = row

    def log(self, msg):
        self.store.log(self.id, msg)

    def set(self, **kw):
        self.store.update(self.id, **kw)


class Worker(threading.Thread):
    def __init__(self, store, client: Client, root: Path, settings, youtube=None, events=None, updater=None, social=None):
        super().__init__(daemon=True)
        self.store, self.client, self.root, self.settings = store, client, root, settings
        self.youtube, self.updater = youtube, updater
        self.social=social or {}
        from .events import Events
        self.events = events or Events(None)
        self.fail_streak = 0
        self._futures = set()
        self._state_lock = threading.Lock()
        self._folder_condition = threading.Condition()
        self._active_folders = set()
        self.stop_event = threading.Event()
        self.scheduler = None
        self._queue_status = None
        self.recovery = RecoveryOutbox(store,self.events)
        self._last_publish=0
        self.local_budget = LocalBudget()

    def run(self):
        self.store.requeue_running()
        self.scheduler = PipelineScheduler(
            self.settings, self.store.is_cancelling,
            self.store.record_phase,
            self._finish_pipeline, Cancelled, self.local_budget)
        try:
            while not self.stop_event.is_set():
                self.scheduler.tick()
                if time.monotonic()-self._last_publish>5:
                    try:self.recovery.publish()
                    except Exception: self.recovery.last_error='故障工单发送异常，稍后重试'
                    self._last_publish=time.monotonic()
                updating=self.updater and self.updater.pending_restart
                proxy_client=self.youtube or next(iter(self.social.values()),None)
                if updating and not self.scheduler.tasks and (not proxy_client or
                    (proxy_client.ninja.users == 0 and not proxy_client.ninja.started_by_us)):
                    self.updater.restart_if_idle(lambda:False)
                if not updating:
                    # Bounded in-memory continuations, not download slots. No task
                    # thread is blocked while waiting for a platform/local/folder lane.
                    for site in PLATFORMS:
                        while self.scheduler.count(site) < 32:
                            row=self.store.next_task(site)
                            if not row:break
                            self.scheduler.add(row['id'],site,self._pipeline(row))
                self._queue_status=self.scheduler.snapshot()
                self.stop_event.wait(.1)
        finally:
            self.scheduler.close()

    def _pipeline(self, row):
        task=Task(self.store,row)
        task.staged=True
        client=yield Stage('prepare','准备任务',self.client.fork)
        child=Worker(self.store,client,self.root,self.settings,self.youtube,self.events,self.updater,self.social)
        child.check(task)
        yield from child.process_plan(task)
        child.check(task)

    def _finish_pipeline(self, tid, error):
        row=self.store.get(tid)
        if not row:return
        task=Task(self.store,row)
        if isinstance(error,Cancelled):
            self.store.finish(tid,'cancelled',finished=time.time(),progress=None)
            task.log('已取消')
            return
        if error:
            msg=explain(error)
            task.log('失败：'+msg)
            self._recover(task,[msg])
            return
        errors=[v.get('note','') for v in row['results'].values() if v.get('status')=='failed']
        if errors:
            self._recover(task,errors)
        else:
            self.store.finish(tid,'done',finished=time.time(),progress=None)
            try:self._after(task,[],True)
            except OSError:task.log('恢复通知暂未写入，任务完成状态已保存')

    def _recover(self, task, errors):
        policy=failure_policy(errors,self.settings.get('auto_retries',2))
        outcome=self.store.fail_or_retry(task.id,errors,policy)
        if outcome not in ('ignored','cancelled') and self.updater:
            self.updater.maybe_stale(' '.join(errors))
        if outcome=='pending_hermes':
            try:self._after(task,errors,False)
            except OSError:task.log('通知目录暂不可写，故障工单已留在数据库等待补发')

    def execute_task(self, row):
        task = Task(self.store, row)
        task.folder_claim = None
        try:
            child = Worker(self.store, self.client.fork(), self.root, self.settings, self.youtube, self.events,
                           self.updater,self.social)
            child._folder_condition = self._folder_condition
            child._active_folders = self._active_folders
            child.check(task)
            child.process(task)
            child.check(task)
            results = self.store.get(task.id)['results']
            errors = [v.get('note', '') for v in results.values() if v.get('status') == 'failed']
            successful = any(v.get('status') == 'ok' for v in results.values())
            with self._state_lock:
                if errors:self._recover(task,errors)
                else:
                    self.store.finish(task.id,'done',finished=time.time(),progress=None)
                    self._after(task,[],True)
        except Cancelled:
            self.store.finish(task.id, 'cancelled', finished=time.time(), progress=None)
            task.log('已取消')
        except Exception as error:
            msg = explain(error)
            task.log('失败：'+msg)
            with self._state_lock:
                self._recover(task,[msg])
        finally:
            if task.folder_claim:
                with self._folder_condition:
                    self._active_folders.discard(task.folder_claim)
                    self._folder_condition.notify_all()

    def concurrency_status(self):
        import copy
        caps=limits(self.settings)
        snap=copy.deepcopy(self._queue_status) if self._queue_status else {
            'platforms':{p:{'limit':caps[p],'active':0,'waiting':0} for p in PLATFORMS},
            'local':{'limit':caps['local'],'active':0,'waiting':0},'waiting_folder':0,'active':0,'limit':sum(caps[p] for p in PLATFORMS)}
        for p in PLATFORMS:snap['platforms'].setdefault(p,{'active':0,'waiting':0,'limit':caps[p]})
        for site,count in self.store.queued_counts().items():
            if site in snap['platforms']:snap['platforms'][site]['waiting']+=count
        for site in PLATFORMS:snap['platforms'][site]['limit']=caps[site]
        snap['local']['limit']=caps['local']
        snap['limit']=sum(caps[p] for p in PLATFORMS)
        return snap

    def _after(self, t, errors, ok):
        """任务结束后：内核过旧时触发更新检查；连续失败时通知。"""
        text = ' '.join(errors)
        if ok:
            if self.fail_streak >= 3:
                self.events.clear('download-failing')
            self.fail_streak = 0
            return
        if self.updater and self.updater.maybe_stale(text):
            t.log('错误看起来与下载内核有关，已触发内核更新检查')
        # 清晰度不足、需要登录这类是账号问题，单独通知，不计入连续失败
        if '大会员' in text or 'YouTube 要求登录' in text:
            return
        self.fail_streak += 1
        if self.fail_streak >= 3:
            self.events.raise_('download-failing', f'下载连续失败 {self.fail_streak} 次，最近一次：{text[:200]}')

    def _bili_selfcheck(self, t, bvid, err):
        """B 站下载失败（非权限问题）时，用 yt-dlp 交叉验证：yt-dlp 能拿到视频说明 B 站改了接口，
        我们自己的 B 站取流代码需要更新，通知用户；yt-dlp 也拿不到则多半是视频本身或网络问题。"""
        from .bili import ytdlp_probe
        h = ytdlp_probe(bvid, self.client.cookie_file)
        if h:
            t.log(f'交叉验证：yt-dlp 能读取此视频（最高 {h}p），本服务的 B 站接口可能已过时')
            self.events.raise_('bili-api', f'B 站下载接口疑似变更：{bvid} 用本服务下载失败（{str(err)[:120]}），'
                               'yt-dlp 却能读取。需要更新 bili-archiver 的 B 站取流代码。')
            if self.updater:
                self.updater.maybe_stale('Unable to extract')

    def check(self, t):
        if self.store.is_cancelling(t.id):
            raise Cancelled()

    def local(self, t, fn, label='本地处理'):
        """A deferred local continuation, or inline execution outside the scheduler."""
        if getattr(t,'staged',False) is True:
            return LocalWork(fn,label)
        return fn()

    def local_stage(self,t,label,fn):
        self.check(t)
        return (yield Stage('local',label,fn))

    def step_plan(self,t,key,lane,label,fn):
        self.check(t)
        if t.row['options'].get('retry_failed_only'):
            previous=(t.row.get('results') or {}).get(key) or {}
            if previous.get('status') in ('ok','none'):
                t.log(f'{key}：保留上次已完成结果')
                return previous
        try:
            value=yield Stage(lane,label,fn)
            while isinstance(value,LocalWork):
                self.check(t)
                value=yield Stage('local',value.label,value.fn)
            value=value or {}
            if not isinstance(value,dict):value={}
            value=dict(value)
            st=value.pop('_status','ok')
            self.store.result(t.id,key,{'status':st,**{k:v for k,v in value.items() if k!='probe'}})
            t.log(f'{key}：'+('完成' if st=='ok' else st)+(('，'+value['note']) if value.get('note') else ''))
            return {'status':st,**value}
        except Cancelled:
            raise
        except Exception as error:
            partial={k:v for k,v in (getattr(error,'result',None) or {}).items() if k not in ('status','probe','note')}
            result={'status':'failed','note':explain(error)[:400],**partial}
            self.store.result(t.id,key,result)
            t.log(f'{key}：失败 {explain(error)}')
            return result

    def task_root(self, t):
        """任务开始时确定下载根目录（提交时指定的，否则用设置里的默认目录），并检查剩余空间。"""
        root = Path(t.row['options'].get('download_dir') or self.settings.get('download_dir') or self.root)
        if hasattr(self.settings, 'check_dir'):
            root = self.settings.check_dir(root)
        else:
            root.mkdir(parents=True, exist_ok=True)
        need = int(self.settings.get('min_free_gb', 0) or 0)
        if need:
            free = shutil.disk_usage(root).free / 2**30
            if free < need:
                self.events.raise_('disk-low', f'下载目录 {root} 剩余空间只有 {free:.1f} GB（设置的下限 {need} GB），任务已暂停排队。')
                raise BiliError(f'下载目录剩余空间 {free:.1f} GB，低于设置的 {need} GB，未开始下载')
            self.events.clear('disk-low')
        return root

    def folder_path(self, t, site, values):
        from .settings import render_folder
        root = self.task_root(t)
        from .platforms import NAMES
        from .settings import DEFAULT_FOLDER
        tpl = self.settings.get('folder_'+site) or DEFAULT_FOLDER[site]
        values = dict(values, site=NAMES[site], date=dt.date.today().isoformat())
        folder = root / render_folder(tpl, values, safe)
        if t.row['options'].get('retry_failed_only') and t.row.get('folder'):
            previous=Path(t.row['folder'])
            if previous.is_absolute() and previous.is_dir():
                if hasattr(self.settings,'check_dir'):
                    self.settings.check_dir(previous,create=False)
                folder=previous
                root=previous.parent
        if root.resolve() not in folder.resolve().parents:
            raise BiliError('归档目录越出下载位置，未开始写入')
        return folder

    def make_folder(self, t, site, values):
        folder=self.folder_path(t,site,values)
        # Duplicate links or colliding naming rules must not write to one folder simultaneously.
        if isinstance(t, Task) and hasattr(t, 'folder_claim'):
            with self._folder_condition:
                while str(folder.resolve()) in self._active_folders:
                    self.check(t)
                    t.set(progress='等待同一视频目录中的任务结束')
                    self._folder_condition.wait(.5)
                t.folder_claim = str(folder.resolve())
                self._active_folders.add(t.folder_claim)
        folder.mkdir(parents=True, exist_ok=True)
        t.set(folder=str(folder))
        return folder

    def folder_plan(self,t,site,values):
        folder=yield Stage('prepare','准备保存目录',lambda:self.folder_path(t,site,values))
        yield ClaimFolder(str(folder.resolve()))
        yield Stage('prepare','创建保存目录',lambda:folder.mkdir(parents=True,exist_ok=True))
        t.set(folder=str(folder))
        return folder

    # ---------- 主流程 ----------
    def process(self, t):
        t.staged=True
        return run_inline(self.process_plan(t))

    def process_plan(self, t):
        opts = t.row['options']
        want = set(opts.get('items') or ALL)
        site=platform_of(t.row['url'])
        if site in ('twitter','tiktok','douyin'):
            if site not in self.social:raise BiliError('该平台尚未启用')
            from .social import social_plan
            return (yield from social_plan(self,t,t.row['url'],opts,want))
        from .youtube import is_youtube
        if is_youtube(t.row['url']):
            if not self.youtube:
                raise BiliError('没有启用 YouTube 下载')
            from .yt_task import youtube_plan
            return (yield from youtube_plan(self,t,t.row['url'],opts,want))
        c = self.client
        bvid, p = yield Stage('bili','解析 B站链接',lambda:c.resolve(t.row['url']))
        v = yield Stage('bili','读取 B站视频信息',lambda:c.view(bvid))
        confirmed = opts.get('preview') or {}
        if confirmed.get('id') and confirmed['id'] != bvid:
            raise BiliError('解析结果与确认的视频不一致，请重新预览')
        pages = v.get('pages') or []
        if p and p not in [x['page'] for x in pages]:
            raise BiliError(f'此视频没有第 {p} P（共 {len(pages)} P）')
        sel = opts.get('pages') or ([p] if p else [x['page'] for x in pages])
        excluded = set(opts.get('exclude_pages') or [])
        pages = [x for x in pages if x['page'] in sel and x['page'] not in excluded]
        if not pages:
            raise BiliError('没有可下载的分 P')
        owner = v.get('owner') or {}
        pub = dt.datetime.fromtimestamp(v.get('pubdate') or 0)
        folder = yield from self.folder_plan(t, 'bili', {
            'up': owner.get('name', '未知UP'), 'uid': owner.get('mid', ''), 'title': v['title'], 'id': bvid,
            'pubdate': pub.strftime('%Y-%m-%d'), 'year': pub.strftime('%Y'), 'month': pub.strftime('%m')})
        t.set(title=v['title'], bvid=bvid)
        user = yield Stage('bili','检查 B站账号',c.nav)
        t.log(f"《{v['title']}》{bvid}，共选 {len(pages)} 个分 P；账号："
              f"{user.get('name') or '未登录'}{'（大会员）' if user.get('vip') else ''}")
        if 'video' in want and not user.get('vip'):
            t.log('提醒：未登录大会员，1080P 高码率、4K 等画质会拿不到')

        manifest = {'app_version': VERSION, 'bvid': bvid, 'aid': v['aid'], 'title': v['title'],
                    'source': f'https://www.bilibili.com/video/{bvid}',
                    'account_vip': bool(user.get('vip')), 'fetched_at': now(), 'pages': []}
        multi = len(v.get('pages') or []) > 1

        for pg in pages:
            self.check(t)
            pdir = folder / safe(f"P{pg['page']:03d}_{pg['part']}") if multi else folder
            yield Stage('prepare','准备分 P 目录',lambda pdir=pdir:pdir.mkdir(parents=True,exist_ok=True))
            tag = f"P{pg['page']}" if multi else ''
            entry = {'page': pg['page'], 'cid': pg['cid'], 'part': pg['part'], 'dir': str(pdir.relative_to(folder))}
            if 'video' in want or 'audio' in want:
                def media_step(pg=pg, pdir=pdir):
                    try:
                        result = self.media(t, bvid, pg['cid'], pdir, 'video' in want, 'audio' in want,
                            {**opts, '_output_title': v['title'], '_output_page': pg['page'] if multi else None,
                             '_output_part': pg['part'] if multi else None})
                    except BiliError as e:
                        if '大会员' not in str(e):
                            self._bili_selfcheck(t, bvid, e)
                        raise
                    self.events.clear('bili-api')
                    return result
                result=yield from self.step_plan(t,f'media{tag}','bili',f'下载 P{pg["page"]} 音视频',media_step)
                entry.update({k:v for k,v in result.items() if k!='probe'})
            if 'subtitle' in want:
                yield from self.step_plan(t,f'subtitle{tag}','bili','获取字幕',
                                         lambda pg=pg,pdir=pdir:self.subs(bvid,pg['cid'],pdir,t))
            if 'danmaku' in want:
                yield from self.step_plan(t,f'danmaku{tag}','bili','获取弹幕',
                                         lambda pg=pg,pdir=pdir:self.danmaku(pg['cid'],pdir,v['title'],t))
            results = self.store.get(t.id)['results']
            media_key = f'media{tag}'
            media_result = results.get(media_key) or {}
            summary = yield Stage('local','生成成品信息',lambda pdir=pdir,media_result=media_result,
                results=results,tag=tag,pg=pg:write_media_info(pdir,media_result,'subtitle' in want,
                    results.get(f'subtitle{tag}'),f'https://www.bilibili.com/video/{bvid}/?p={pg["page"]}'))
            if summary:
                self.store.result(t.id,media_key,{**media_result,'subtitles':summary})
                entry['subtitles'] = summary
            manifest['pages'].append(entry)
        if 'meta' in want:
            def metadata():
                try:v['tags']=c.get('https://api.bilibili.com/x/tag/archive/tags',{'bvid':bvid})
                except Exception:pass
                def save():
                    (folder/'metadata.json').write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
                    (folder/'description.txt').write_text(describe(v),encoding='utf-8')
                    return {'note':'简介已保存'}
                return self.local(t,save,'保存简介与元数据')
            yield from self.step_plan(t,'meta','bili','读取标签与简介',metadata)
        if 'cover' in want:
            yield from self.step_plan(t,'cover','bili','下载封面',lambda:self.cover(v,folder,t))
        if 'comment' in want:
            yield from self.step_plan(t,'comment','bili','获取评论',lambda:self.comment(t,v,folder,opts))
        manifest['results'] = self.store.get(t.id)['results']
        yield Stage('local','保存归档清单',lambda:(folder/'manifest.json').write_text(
            json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8'))
        t.log('完成')

    def step(self, t, res, key, fn):
        self.check(t)
        if t.row['options'].get('retry_failed_only'):
            previous=(t.row.get('results') or {}).get(key) or {}
            if previous.get('status') in ('ok','none'):
                t.log(f'{key}：保留上次已完成结果')
                return
        try:
            info = fn() or {}
            if not isinstance(info, dict):
                info = {}
            st = info.pop('_status', 'ok')
            res(key, st, **{k: v for k, v in info.items() if k != 'probe'})
            names = {'ok': '完成', 'none': '无内容'}
            t.log(f"{key}：{names.get(st, st)}{'，' + info['note'] if info.get('note') else ''}")
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            partial = {k: v for k, v in (getattr(e, 'result', None) or {}).items()
                       if k not in ('status', 'note', 'probe')}
            res(key, 'failed', note=explain(e)[:400], **partial)
            t.log(f'{key}：失败 {explain(e)}')

    # ---------- 各资源 ----------
    def media(self, t, bvid, cid, pdir, want_video, want_audio, opts):
        video, audio, info = self.client.best_streams(
            bvid, cid, opts.get('codec') or self.settings.get('codec', 'auto'),
            self.settings.get('dynamic', 'sdr'))
        t.log(f"画质：{info['qn_name']} {info['width']}x{info['height']} {info['codec']}"
              f"（此视频最高 {info['max_qn_name']}）")
        if want_video and info['limited'] and not opts.get('allow_lower'):
            if not self.client.nav().get('vip'):
                self.events.raise_('bili-login', 'B 站账号未登录或大会员已失效，高清视频下载被停止。请在下载页面重新扫码登录。',
                                   'warn')
            raise BiliError(f"只拿到 {info['qn_name']}，此视频最高 {info['max_qn_name']}，已停止视频下载。"
                            '请扫码登录有效大会员后重试；确认接受较低画质时，提交任务勾选「允许低于最高画质」。')
        if want_video and info['limited']:
            t.log(f"已按选择接受较低画质：{info['qn_name']}")
        low_source = info['max_qn'] < 80
        if want_video and not audio and not info.get('source_audio_absent'):
            raise BiliError('未获得音轨，停止生成不完整成果')
        if info.get('source_audio_absent'):
            t.log('两次取流均未提供音轨，将检查所选视频是否内嵌音轨；源无音轨时按无声视频保存')
        tmp = pdir / '.parts'
        tmp.mkdir(exist_ok=True)
        vf = af = None
        if want_video or (want_audio and not audio and info.get('source_audio_absent')):
            if getattr(t,'staged',False) is True:self.store.record_phase(t.id,'downloading','下载视频流')
            vf = self.fetch(t, Client.urls(video), tmp / f"video-{video['id']}-{safe(video.get('codecs', ''))}.m4s", '视频',
                            renew=lambda: self.renew_stream(bvid,cid,video,True))
        if audio:
            if getattr(t,'staged',False) is True:self.store.record_phase(t.id,'downloading','下载音频流')
            af = self.fetch(t, Client.urls(audio), tmp / f"audio-{audio['id']}.m4s", '音频',
                            renew=lambda: self.renew_stream(bvid,cid,audio,False))
        info={**info,'output_title':opts.get('_output_title') or bvid,'output_id':bvid,
              'output_page':opts.get('_output_page'),'output_part':opts.get('_output_part')}
        return self.local(t,lambda:self.finish_media(t,pdir,want_video,want_audio,info,audio,vf,af,tmp,low_source),
                          '合并音视频与检查成品')

    def finish_media(self,t,pdir,want_video,want_audio,info,audio,vf,af,tmp,low_source):
        self.check(t)
        out = {}
        source=probe(vf) if vf else {}
        source_video=next((s for s in source.get('streams',[]) if s.get('codec_type')=='video'),{})
        source_audio=next((s for s in source.get('streams',[]) if s.get('codec_type')=='audio'),None)
        if vf and not source_video:raise BiliError('原始视频分片无法识别')
        if not af and source_audio:
            af=vf;audio={'codecs':source_audio.get('codec_name','')}
        if want_video:
            if (source_video.get('width'),source_video.get('height'))!=(info['width'],info['height']):
                raise BiliError('原始视频分辨率校验失败')
            source_fps=frame_rate(source_video.get('avg_frame_rate'))
            expected_fps=frame_rate(info.get('fps'))
            if not source_fps or (expected_fps and abs(expected_fps-source_fps)>1.5):
                raise BiliError(f'原始视频帧率校验失败：要求 {expected_fps}，实际 {source_fps}')
            if info.get('source_fps_raw') and frame_rate(info['source_fps_raw'])!=source_fps:
                t.log(f'帧率核对：接口 {info["source_fps_raw"]}，所选档位 {expected_fps}，原片实测 {source_fps} fps')
            expect_audio=bool(af or source_audio)
            if not expect_audio and not info.get('source_audio_absent'):
                raise BiliError('原始文件缺少音轨，且未确认源视频无声')
            acodec = str((audio or {}).get('codecs', ''))
            mkv = 'flac' in acodec or info['qn'] == 126
            target = pdir / video_name(info.get('output_title') or pdir.name, info.get('output_id') or pdir.name,
                                      '.mkv' if mkv else '.mp4', info.get('output_page'), info.get('output_part'))
            partial = tmp / ('merge.mkv' if mkv else 'merge.mp4')
            cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-i', str(vf)]
            if af:cmd+=['-i',str(af)]
            cmd+=['-c','copy','-map','0:v:0']
            if expect_audio:cmd+=['-map','1:a:0' if af else '0:a:0']
            if not mkv:
                cmd += ['-movflags', '+faststart']
            cmd.append(str(partial))
            try:
                run(cmd)
            except BiliError:
                partial.unlink(missing_ok=True)
                raise
            out['probe'] = probe(partial)
            streams = out['probe'].get('streams', [])
            actual = next((s for s in streams if s.get('codec_type') == 'video'), {})
            if (actual.get('width'), actual.get('height')) != (info['width'], info['height']):
                raise BiliError('输出视频分辨率校验失败')
            if expect_audio and not any(s.get('codec_type') == 'audio' for s in streams):
                raise BiliError('输出文件缺少音轨')
            actual_fps = frame_rate(actual.get('avg_frame_rate'))
            if not actual_fps or abs(source_fps-actual_fps)>max(.1,source_fps*.005):
                raise BiliError(f'输出帧率校验失败：原片 {source_fps}，实际 {actual_fps}')
            out.update(fps=frame_rate(actual.get('avg_frame_rate')),
                       codec=actual.get('codec_name') or info['codec'],
                       duration=(out['probe'].get('format') or {}).get('duration'),
                       audio_codec=next((s.get('codec_name') for s in streams if s.get('codec_type') == 'audio'),None),
                       has_audio=expect_audio, source_audio_absent=not expect_audio,
                       source_fps_raw=info.get('source_fps_raw'),source_fps=source_fps,
                       embedded_subtitles=sum(s.get('codec_type') == 'subtitle' for s in streams))
            partial.replace(target)
            out['file'] = target.name
        if want_audio and af:
            codec = str(audio.get('codecs', ''))
            ext = 'flac' if 'flac' in codec else ('mka' if 'ec-3' in codec else 'm4a')
            atarget = pdir / f'audio.{ext}'
            apart = tmp / f'audio-out.{ext}'
            try:
                run(['ffmpeg', '-y', '-loglevel', 'error', '-i', str(af), '-c', 'copy', '-vn', str(apart)])
            except BiliError as error:
                if out.get('file'):
                    out.update(width=info['width'], height=info['height'])
                    raise PartialMediaError(str(error), out) from error
                raise
            apart.replace(atarget)
            out['audio'] = atarget.name
        elif want_audio and info.get('source_audio_absent'):
            out.update(audio_status='none',audio_note='源视频无音轨',has_audio=False,source_audio_absent=True)
            if not want_video:out['_status']='none'
        elif want_audio:
            raise BiliError('没有可用的音频流')
        shutil.rmtree(tmp, ignore_errors=True)
        out.update({k: info[k] for k in ('qn', 'qn_name', 'max_qn_name', 'width', 'height', 'limited')})
        out.setdefault('codec', info['codec'])
        out.setdefault('fps', frame_rate(info.get('fps')))
        out['note'] = f"{info['qn_name']} {info['width']}x{info['height']}"
        if out.get('source_audio_absent'):out['note']+='（源视频无音轨）'
        if low_source:
            out['note'] += '（源视频最高只有这个清晰度）'
        return out

    def renew_stream(self, bvid, cid, original, video):
        data = self.client.playurl(bvid,cid,original['id'] if video else 127)
        dash = data.get('dash') or {}
        streams = list(dash.get('video' if video else 'audio') or [])
        if not video:
            streams += (dash.get('dolby') or {}).get('audio') or []
            if (dash.get('flac') or {}).get('audio'):streams.append(dash['flac']['audio'])
        same = next((s for s in streams if s.get('id')==original.get('id') and
                     s.get('codecs')==original.get('codecs')),None)
        if not same:raise BiliError('重新解析未获得原画质和编码，停止以避免降画质')
        return Client.urls(same)

    def fetch(self, t, urls, path, label, renew=None):
        last = None
        for attempt in range(6):
            for url in urls:
                try:
                    return self._fetch(t, url, path, label)
                except Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001
                    last = e
            if renew and isinstance(last, urllib.error.HTTPError) and last.code in (401,403,410):
                self.check(t)
                t.log(f'{label}资源地址被拒绝，重新获取同画质地址后重试')
                urls = renew()
            wait = 3 * (attempt + 1)
            t.log(f'{label}下载中断，{wait} 秒后重试：{safe_error(last)}')
            for _ in range(wait * 2):
                self.check(t)
                time.sleep(0.5)
        raise BiliError(f'{label}下载失败：{last}')

    def _fetch(self, t, url, path, label):
        done = path.stat().st_size if path.exists() else 0
        h = self.client.headers()
        if done:
            h['Range'] = f'bytes={done}-'
        req = urllib.request.Request(url, headers=h)
        try:
            r = self.client.opener.open(req, timeout=60)
        except urllib.error.HTTPError as e:
            # 已有文件就是完整文件时，服务器对续传返回 416
            if e.code == 416 and done:
                total = _content_range_total(e.headers.get('Content-Range'))
                if total and total == done:
                    return path
                path.unlink(missing_ok=True)
            raise
        with r:
            response_status = getattr(r, 'status', getattr(r, 'code', None))
            content_length = r.headers.get('Content-Length')
            try:
                content_length = int(content_length) if content_length is not None else None
            except (TypeError, ValueError):
                content_length = None

            # Validate the server byte range before appending to a partial file.
            range_info = _content_range(r.headers.get('Content-Range'))
            if response_status == 206:
                if not range_info or range_info[0] != done:
                    path.unlink(missing_ok=True)
                    raise BiliError(f'{label}续传响应的 Content-Range 与本地偏移不一致，已丢弃并重试')
                range_start, range_end, declared_total = range_info
                if declared_total is None or range_end != declared_total - 1:
                    path.unlink(missing_ok=True)
                    raise BiliError(f'{label}续传响应未覆盖到文件末尾或未声明总长度，已丢弃并重试')
                range_length = range_end - range_start + 1
                if content_length is not None and content_length != range_length:
                    path.unlink(missing_ok=True)
                    raise BiliError(f'{label}续传响应长度与 Content-Range 不一致，已丢弃并重试')
                expected_total = declared_total
            else:
                expected_total = None

            if done and response_status != 206:
                done = 0
            total = expected_total or (done + content_length if content_length is not None else 0)
            mode = 'ab' if done else 'wb'
            last = time.time()
            got = done
            with open(path, mode) as f:
                while True:
                    self.check(t)
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if time.time() - last > 2:
                        self.store.update(t.id, progress=f'{label} {got / 1048576:.0f}/{total / 1048576:.0f} MB')
                        last = time.time()
        if total and path.stat().st_size != total:
            raise BiliError('文件不完整')
        return path

    def subs(self, bvid, cid, pdir, t=None):
        subs = self.client.subtitles(bvid, cid)
        if not subs:
            return {'_status': 'none', 'note': '此视频没有字幕（未登录时也可能拿不到）'}
        return self.local(t,lambda:self.save_subs(subs,pdir),'转换并保存字幕')

    def save_subs(self,subs,pdir):
        d = pdir / 'subtitles'
        d.mkdir(exist_ok=True)
        names = []
        for s in subs:
            n = safe(s['lan'] or 'sub')
            (d / f'{n}.json').write_text(json.dumps(s['body'], ensure_ascii=False), encoding='utf-8')
            (d / f'{n}.srt').write_text(subtitle_to_srt(s['body']), encoding='utf-8')
            (d / f'{n}.txt').write_text(subtitle_to_txt(s['body']), encoding='utf-8')
            names.append(f"{s['name']}{'(AI)' if s['ai'] else ''}")
        return {'note': '、'.join(names), 'tracks': [
            {'language': s['lan'], 'kind': 'auto' if s['ai'] else 'manual',
             'file': f"subtitles/{safe(s['lan'] or 'sub')}.srt"} for s in subs]}

    def danmaku(self, cid, pdir, title, t=None):
        xml = self.client.danmaku_xml(cid)
        return self.local(t,lambda:self.save_danmaku(xml,pdir,title),'转换 ASS 弹幕')

    def save_danmaku(self,xml,pdir,title):
        d = pdir / 'danmaku'
        d.mkdir(exist_ok=True)
        (d / 'danmaku.xml').write_bytes(xml)
        ass, n = danmaku_to_ass(xml, title, self.settings)
        (d / 'danmaku.ass').write_text(ass, encoding='utf-8')
        return {'note': f'{n} 条'}

    def cover(self, v, folder, t=None):
        url = v.get('pic', '')
        if url.startswith('//'):
            url = 'https:' + url
        data = self.client.get(url, raw=True)
        ext = Path(url.split('?')[0]).suffix or '.jpg'
        def save():
            (folder/f'cover{ext}').write_bytes(data)
            return {'note':f'{len(data)//1024} KB'}
        return self.local(t,save,'保存封面')

    def comment(self, t, v, folder, opts):
        limit = int(opts.get('comment_limit') or self.settings.get('comment_limit', 500))
        per = int(opts.get('reply_limit') or self.settings.get('reply_limit', 20))
        cs = self.client.comments(v['aid'], limit, per,
                                  log=lambda m: (self.check(t), self.store.update(t.id, progress=m)))
        return self.local(t,lambda:self.save_comments(cs,v,folder,limit,per),'整理评论 JSON / CSV / HTML')

    def save_comments(self,cs,v,folder,limit,per):
        d = folder / 'comments'
        d.mkdir(exist_ok=True)
        (d / 'comments.json').write_text(json.dumps({'fetched_at': now(), 'limit': limit,
                                                     'reply_limit': per, 'total_reported':
                                                     (v.get('stat') or {}).get('reply'),
                                                     'comments': cs}, ensure_ascii=False, indent=1), encoding='utf-8')
        (d / 'comments.csv').write_text(comments_to_csv(cs), encoding='utf-8-sig')
        (d / 'comments.html').write_text(comments_to_html(cs, v['title']), encoding='utf-8')
        tops = sum(1 for c in cs if not c['parent'])
        return {'note': f"主评论 {tops} 条，回复 {len(cs) - tops} 条（视频共 {(v.get('stat') or {}).get('reply')}）"}


class Cancelled(Exception):
    pass


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise BiliError('ffmpeg 失败：' + p.stderr[-500:])


def probe(path):
    p = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                        'stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,duration', '-show_entries', 'format=duration,size',
                        '-of', 'json', str(path)], capture_output=True, text=True)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {}


def describe(v):
    """生成便于阅读的视频简介文本。desc_v2 里的 @用户 段落会还原为 @昵称。"""
    parts = []
    for d in v.get('desc_v2') or []:
        parts.append(('@' + d.get('raw_text', '')) if d.get('type') == 2 else d.get('raw_text', ''))
    body = ''.join(parts) or v.get('desc') or ''
    owner = v.get('owner') or {}
    pub = dt.datetime.fromtimestamp(v.get('pubdate') or 0).strftime('%Y-%m-%d %H:%M')
    tags = ' '.join('#' + (t.get('tag_name') or '') for t in (v.get('tags') or []) if t.get('tag_name'))
    head = [f"标题：{v.get('title', '')}",
            f"UP主：{owner.get('name', '')}（UID {owner.get('mid', '')}）",
            f"发布时间：{pub}",
            f"链接：https://www.bilibili.com/video/{v.get('bvid', '')}"]
    if v.get('tname'):
        head.append(f"分区：{v['tname']}")
    if tags:
        head.append(f'标签：{tags}')
    return '\n'.join(head) + '\n\n简介：\n' + (body.strip() or '（无简介）') + '\n'


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


_ = html
