"""Read-only link previews and server-bound confirmation receipts.

Preview workers fetch metadata/format lists only. They never create tasks, download
media, save cookies or create output folders. Signed media URLs are discarded.
"""
import copy
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, parse_qs

from .bili import BiliError
from .media_info import frame_rate, codec_name
from .youtube import pick_best
from .version import VERSION
from .ninja import NinjaError
from .download_errors import safe_error, explain


class PreviewError(ValueError):
    pass


def source_link(text):
    """Reject unsupported/ambiguous inputs instead of extracting an ID from the wrong website."""
    urls = re.findall(r'https?://[^\s<>"\u3000]+', text)
    if len(urls) > 1:
        raise PreviewError('一行检测到多个链接，请每行只放一个视频链接')
    if urls:
        raw = urls[0].rstrip('。，）)]')
        u = urlsplit(raw)
        host = (u.hostname or '').lower()
        if u.username or u.password or u.port not in (None, 80, 443):
            raise PreviewError('不支持带账号信息或特殊端口的链接')
        from .platforms import social_link
        try:social=social_link(raw)
        except ValueError as exc:raise PreviewError(str(exc)) from exc
        if social:return social
        if host in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be', 'www.youtu.be'):
            if host.endswith('youtu.be'):
                vid = u.path.strip('/')
            elif u.path == '/watch':
                vid = parse_qs(u.query).get('v', [''])[0]
            elif u.path.startswith(('/shorts/', '/live/', '/embed/')):
                vid = u.path.split('/')[2]
            else:
                vid = ''
            if not re.fullmatch(r'[\w-]{11}', vid, re.ASCII):
                raise PreviewError('请提供单个 YouTube 视频链接，暂不接受频道或播放列表')
            return 'youtube', f'https://www.youtube.com/watch?v={vid}'
        if host == 'b23.tv':
            if not re.fullmatch(r'/[A-Za-z0-9]+/?', u.path):
                raise PreviewError('B站短链格式不正确')
            return 'bili', 'https://b23.tv'+u.path
        if host in ('bilibili.com', 'www.bilibili.com', 'm.bilibili.com'):
            match = re.search(r'/video/(BV[A-Za-z0-9]{10}|av\d+)(?:/|$)', u.path)
            if not match:
                raise PreviewError('请提供 B站普通投稿视频链接')
            p = parse_qs(u.query).get('p', [None])[0]
            if p is not None and (not p.isdigit() or int(p) < 1):
                raise PreviewError('分 P 参数必须是正整数')
            return 'bili', 'https://www.bilibili.com/video/'+match[1]+('/?p='+p if p else '/')
        raise PreviewError('仅支持 B站、YouTube、Twitter/X、TikTok、抖音的单条视频链接')
    if re.fullmatch(r'BV[A-Za-z0-9]{10}|av\d+', text.strip()):
        return 'bili', text.strip()
    raise PreviewError('未找到有效的视频链接或 BV 号，请重新复制')


def public_quality(info):
    return {k: info.get(k) for k in ('width', 'height', 'codec', 'dynamic_range', 'limited', 'max_qn_name')} | {
        'fps': frame_rate(info.get('fps')), 'codec_name': codec_name(info.get('codec'))}


class Resolver:
    def __init__(self, client, youtube, settings, social=None):
        self.client, self.youtube, self.settings = client, youtube, settings
        self.social=social or {}

    def __call__(self, text):
        site, canonical = source_link(text)
        if site in self.social:
            from .social import preview
            return preview(self.social[site],canonical)
        if site == 'youtube':
            if not self.youtube:
                raise PreviewError('当前未启用 YouTube 下载')
            return self.youtube_preview(canonical)
        c = self.client.fork()
        bvid, page = c.resolve(canonical)
        v = c.view(bvid)
        pages = [{'page': int(p['page']), 'cid': p['cid'], 'title': p.get('part', ''),
                  'duration': p.get('duration')} for p in v.get('pages') or []]
        if not pages or (page is not None and page not in [p['page'] for p in pages]):
            raise PreviewError('链接指定的分 P 不存在，请检查复制的链接')
        first = next(p for p in pages if p['page'] == page) if page else pages[0]
        info = {'site': 'bili', 'id': bvid, 'url': f'https://www.bilibili.com/video/{bvid}/',
                'title': v.get('title', bvid), 'author': (v.get('owner') or {}).get('name', ''),
                'duration': v.get('duration'), 'thumbnail': v.get('pic', ''),
                'description': (v.get('desc') or '')[:2000], 'published': v.get('pubdate'),
                'pages': pages, 'selected_pages': [page] if page else [p['page'] for p in pages],
                'quality_page': first['page'], 'warnings': []}
        try:
            _, _, q = c.best_streams(bvid, first['cid'], self.settings.get('codec', 'auto'),
                                     self.settings.get('dynamic', 'sdr'))
            info['quality'] = public_quality(q)
            if q.get('limited'):
                info['warnings'].append('当前账号未获得视频最高画质；可先去账号页登录后重新解析。')
        except Exception:
            info['quality'] = None
            info['warnings'].append('暂未查到可用画质，确认下载后会重新解析；不能保证此次能下载。')
        try:
            s = c.subtitle_tracks(bvid, first['cid'])
            info['subtitles'] = {'state': s['state'], 'tracks': [
                {'language': x.get('lan'), 'name': x.get('lan_doc'),
                 'kind': 'auto' if str(x.get('lan', '')).startswith('ai-') or x.get('type') == 1 else 'manual'}
                for x in s['tracks']]}
        except Exception:
            info['subtitles'] = {'state': 'unknown', 'tracks': []}
        return info

    def youtube_preview(self, url):
        yt = self.youtube
        raw, cookies, proxy = yt.resolve(url, lambda _: None)
        try:
            if raw.get('is_live') or raw.get('_type') == 'playlist':
                raise PreviewError('暂不支持正在直播的内容或播放列表，请选择单个视频')
            q = None
            warnings = []
            try:
                _, _, q = pick_best(raw.get('formats') or [], self.settings.get('dynamic', 'sdr'),
                                    self.settings.get('codec', 'auto'))
            except BiliError:
                warnings.append('暂未查到可用画质，下载时会重新解析。')
            if raw.get('_ba_format_warnings'):
                warnings.append('YouTube 跳过了部分格式，当前可见画质可能不完整。')
            tracks = [{'language': k, 'name': k, 'kind': 'manual'} for k in (raw.get('subtitles') or {}) if k != 'live_chat']
            auto = raw.get('automatic_captions') or {}
            original = raw.get('language') or ''
            original_keys = [k for k in (original+'-orig',original) if original and k in auto]
            tracks.extend({'language': k, 'name': k, 'kind': 'auto'} for k in original_keys[:1])
            if not tracks and auto:
                tracks = [{'language': k, 'name': k, 'kind': 'auto'} for k in ('zh-Hans','zh-Hant','en') if k in auto]
            thumbs = raw.get('thumbnails') or []
            thumbnail = raw.get('thumbnail') or (thumbs[-1].get('url') if thumbs else '')
            return {'site': 'youtube', 'id': raw['id'], 'url': 'https://www.youtube.com/watch?v='+raw['id'],
                    'title': raw.get('title', raw['id']), 'author': raw.get('channel') or raw.get('uploader', ''),
                    'duration': raw.get('duration'), 'thumbnail': thumbnail, 'description': (raw.get('description') or '')[:2000],
                    'published': raw.get('upload_date'), 'pages': [], 'selected_pages': [], 'quality_page': None,
                    'quality': public_quality(q) if q else None, 'warnings': warnings,
                    'subtitles': {'state': 'available' if tracks or auto else 'none', 'tracks': tracks}}
        finally:
            yt.ninja.release()


class Previews:
    def __init__(self, resolver, ttl=900, clock=time.time):
        self.resolver, self.ttl, self.clock = resolver, ttl, clock
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='link-preview')
        self.records = {}

    def start(self, lines):
        if not isinstance(lines, str):
            raise PreviewError('链接格式不正确')
        lines = list(dict.fromkeys(x.strip() for x in lines.splitlines() if x.strip()))
        if not 1 <= len(lines) <= 50 or any(len(x) > 4096 for x in lines):
            raise PreviewError('每次解析 1–50 条链接，每条不超过 4096 字符')
        with self.lock:
            self.records = {k: v for k, v in self.records.items() if v['state'] == 'loading' or self.clock() < v['expires_at']}
            if sum(r['state'] == 'loading' for r in self.records.values()) >= 3 or len(self.records) >= 50:
                raise PreviewError('已有较多链接在解析，请稍后重试')
            key = secrets.token_urlsafe(24)
            self.records[key] = {'id': key, 'state': 'loading', 'entries': [], 'total': len(lines),
                                 'expires_at': self.clock()+self.ttl, 'app_version': VERSION, 'confirmations': {}}
            self.pool.submit(self._resolve, key, lines)
            return self.get(key)

    def _resolve(self, key, lines):
        for i, text in enumerate(lines):
            with self.lock:
                r = self.records.get(key)
                if not r:
                    return
            try:
                entry = dict(self.resolver(text), index=i, status='ok', input=text)
            except (PreviewError, BiliError, NinjaError) as error:
                # API errors may contain signed media URLs; don't put those in previews.
                msg = safe_error(explain(error))[:300]
                entry = {'index': i, 'status': 'failed', 'input': text, 'error': msg}
            except Exception:
                entry = {'index': i, 'status': 'failed', 'input': text, 'error': '解析失败，请检查链接、账号或网络后重试'}
            with self.lock:
                if key not in self.records:
                    return
                self.records[key]['entries'].append(entry)
        with self.lock:
            if key in self.records:
                self.records[key]['state'] = 'ready'
                self.records[key]['expires_at'] = self.clock()+self.ttl

    def get(self, key):
        with self.lock:
            r = self.records.get(key)
            if not r or (r['state'] != 'loading' and self.clock() >= r['expires_at']):
                raise PreviewError('预览已过期或服务已重启，请重新解析链接')
            return copy.deepcopy({k: v for k, v in r.items() if k != 'confirmations'})

    def confirm(self, key, selections, options, store):
        with self.lock:
            r = self.get(key)
            if r['state'] != 'ready':
                raise PreviewError('链接还在解析，请完成后再确认')
            if not isinstance(selections, list) or not selections:
                raise PreviewError('请至少勾选一个已解析的视频')
            jobs, seen = [], set()
            for selection in selections:
                if not isinstance(selection, dict) or type(selection.get('index')) is not int:
                    raise PreviewError('预览选择格式不正确')
                index = selection['index']
                if index in seen:
                    raise PreviewError('重复的视频选择')
                seen.add(index)
                entry = next((x for x in r['entries'] if x['index'] == index and x['status'] == 'ok'), None)
                if not entry:
                    raise PreviewError('不能提交解析失败的链接')
                opts = copy.deepcopy(options)
                if entry['site'] in ('twitter','tiktok','douyin') and not set(opts.get('items') or [])&{'video','audio','cover','meta'}:
                    raise PreviewError('新平台请选择视频、音频、封面或简介，其他资源暂未接入')
                if entry['site'] == 'bili':
                    pages = selection.get('pages')
                    valid = {p['page'] for p in entry['pages']}
                    if not isinstance(pages, list) or not pages or any(type(p) is not int or p not in valid for p in pages):
                        raise PreviewError('请选择有效的分 P')
                    opts['pages'] = sorted(set(pages))
                opts['preview'] = {'title': entry['title'], 'id': entry['id'], 'site': entry['site'],
                                   'author': entry['author'], 'duration': entry['duration'],
                                   'version': VERSION}
                jobs.append((entry['url'], opts))
            # One receipt can only be submitted once; repeated clicks return its task IDs.
            # A changed selection needs a new preview, never reuses a receipt silently.
            import json
            signature = json.dumps(jobs, ensure_ascii=False, sort_keys=True)
            previous = self.records[key]['confirmations']
            if previous:
                if signature not in previous:
                    raise PreviewError('这份预览已提交过；需要更改选择时请重新解析')
                return previous[signature]
            ids = store.add_many(jobs)
            previous[signature] = ids
            return ids
