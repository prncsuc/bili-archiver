"""YouTube 下载：调用 yt-dlp（Python 库），清晰度、帧率优先，不静默降画质。

- 先取信息（-J 等价），算出「该视频可提供的最高分辨率和帧率」，选出对应的视频流；
- 选出的流必须等于最高档，否则停止（除非 allow_lower）；
- 视频、音频分别下载后由 yt-dlp 调用 FFmpeg 合并，合并后用 ffprobe 核对分辨率、帧率、音轨；
- 经 Ninja 代理时连接常断，靠 yt-dlp 自带的断点续传和大量重试；不用 FFmpeg 直接拉流。
"""
import json
import math
import os
import re
import shutil
import subprocess
import time
import copy
import tempfile
import threading
import urllib.request
import urllib.error
from contextlib import contextmanager
from pathlib import Path

from .bili import BiliError
from .download_errors import safe_error

YT_RE = re.compile(r'(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})')

# 同分辨率、同帧率时的编码偏好：兼容性 > 体积
CODEC_RANK = {'avc1': 3, 'vp09': 2, 'vp9': 2, 'av01': 1}


def is_youtube(text):
    return bool(YT_RE.search(text or ''))


def video_id(text):
    m = YT_RE.search(text or '')
    if not m:
        raise BiliError('没有找到 YouTube 视频 ID')
    return m.group(1)


class LoginRequired(BiliError):
    """需要 YouTube 登录（Cookie）才能继续。"""


def _codec(f):
    c = (f.get('vcodec') or '').lower()
    return next((r for k, r in CODEC_RANK.items() if c.startswith(k)), 0)


def _is_hdr(f):
    return (f.get('dynamic_range') or 'SDR').upper() != 'SDR'



def _fps(f):
    try:
        raw = str(f.get('fps') or 0)
        if '/' in raw:
            numerator, denominator = raw.split('/', 1)
            value = float(numerator) / float(denominator)
        else:
            value = float(raw)
        return value if value > 0 and math.isfinite(value) else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0

def pick_best(formats, dynamic='sdr', codec='auto'):
    """返回 (视频流, 音频流, 信息)。视频按 分辨率 > 帧率 > 编码偏好 > 码率 选择。"""
    videos = [f for f in formats if f.get('vcodec') not in (None, 'none') and f.get('height')
              and f.get('protocol') not in ('mhtml',) and not f.get('has_drm')]
    audios = [f for f in formats if f.get('vcodec') in (None, 'none') and f.get('acodec') not in (None, 'none')
              and not f.get('has_drm')]
    if not videos:
        raise BiliError('没有可用的视频流（可能被平台限制，或该视频有 DRM）')

    def size(f):
        # 竖屏视频用短边比较清晰度
        return min(f.get('width') or f['height'], f['height']), max(f.get('width') or 0, f['height'])

    best_size = max(size(f) for f in videos)
    best_fps = max(_fps(f) for f in videos if size(f) == best_size)
    top = [f for f in videos if size(f) == best_size and _fps(f) == best_fps]
    if dynamic == 'sdr' and any(not _is_hdr(f) for f in top):
        top = [f for f in top if not _is_hdr(f)]
    # This is the highest observed format set, not proof of every format YouTube
    # may offer. The caller separately blocks extraction warnings about missing formats.

    def rank(f):
        pref = 9 if codec != 'auto' and (f.get('vcodec') or '').startswith(codec) else 0
        # 合并到一个文件里的流（有音频）排后，优先独立视频流
        return (pref, f.get('acodec') in (None, 'none'), _codec(f), f.get('tbr') or 0)
    video = max(top, key=rank)

    def arank(a):
        lang = 1 if (a.get('format_note') or '').lower().find('original') >= 0 or a.get('language_preference', 0) > 0 else 0
        return (lang, a.get('abr') or a.get('tbr') or 0)
    audio = max(audios, key=arank) if audios and video.get('acodec') in (None, 'none') else None
    info = {'width': video.get('width'), 'height': video.get('height'), 'fps': _fps(video),
            'codec': video.get('vcodec'), 'dynamic_range': video.get('dynamic_range') or 'SDR',
            'format_id': video['format_id'] + ('+' + audio['format_id'] if audio else ''),
            'label': f"{video.get('height')}p"+(str(round(_fps(video))) if _fps(video) else '')}
    return video, audio, info


class YouTube:
    def __init__(self, data_dir, ninja, settings, log_global=print):
        self.data_dir = Path(data_dir)
        self.cookie_file = self.data_dir / 'youtube-cookies.txt'
        self.ninja = ninja
        self.settings = settings
        self.log_global = log_global
        self.cookie_lock = threading.Lock()

    # ---------- 登录（Cookie） ----------
    def has_cookies(self):
        return self.cookie_file.exists() and self.cookie_file.stat().st_size > 0

    def save_cookies(self, text):
        text = text.replace('\r\n', '\n')
        first = text.lstrip().splitlines()[0] if text.strip() else ''
        if not first.startswith('# Netscape HTTP Cookie File') and not first.startswith('# HTTP Cookie File'):
            raise BiliError('不是 Netscape 格式的 cookies.txt（第一行应为 # Netscape HTTP Cookie File）')
        if 'youtube.com' not in text:
            raise BiliError('cookies.txt 里没有 youtube.com 的 Cookie')
        with self.cookie_lock:
            tmp = self.cookie_file.with_suffix('.tmp')
            tmp.write_text(text, encoding='utf-8')
            os.chmod(tmp, 0o600)
            tmp.replace(self.cookie_file)

    def clear_cookies(self):
        with self.cookie_lock:
            self.cookie_file.unlink(missing_ok=True)

    def probe_stream(self, stream, headers, proxy):
        """Small GET before retrying a stale endpoint; never downloads a whole media file."""
        url=stream.get('url')
        if not url:
            return False
        from .network import opener as make_opener
        opener=make_opener(proxy)
        request=urllib.request.Request(url,headers={**headers,**stream.get('http_headers',{}),
                                                   'Range':'bytes=0-8191'})
        for attempt in range(2):
            try:
                with opener.open(request,timeout=10) as response:
                    return bool(response.read(8192))
            except urllib.error.HTTPError as error:
                error.close()
                if error.code in (401,403,404,410):return False
            except OSError:
                pass
        return False

    @contextmanager
    def session_cookies(self, options, use_cookies):
        """yt-dlp saves its cookie jar on close. Give every concurrent request a private copy."""
        options.pop('cookiefile', None)
        private = None
        try:
            with self.cookie_lock:
                if use_cookies and self.has_cookies():
                    fd, private = tempfile.mkstemp(prefix='yt-session-', dir=self.data_dir)
                    with os.fdopen(fd, 'wb') as f:
                        f.write(self.cookie_file.read_bytes())
                    options['cookiefile'] = private
            yield options
        finally:
            if private:
                Path(private).unlink(missing_ok=True)

    # ---------- yt-dlp ----------
    def _opts(self, proxy, use_cookies, log, extra=None, warns=None):
        import yt_dlp  # noqa: F401  延迟导入，便于更新后重载
        warns = warns if warns is not None else []

        class L:
            def debug(self, m):
                if m.startswith('[download]') and '%' in m:
                    return
                if 'pot' in m and 'Generating' in m:
                    log(m)

            def info(self, m):
                pass

            def warning(self, m):
                if 'Unknown codec' in m or 'impersonat' in m.lower():
                    return
                if re.search(r'formats? (have been|may be) (skipped|missing)|Some formats may be missing|'
                             r'missing a PO Token|SABR', m, re.I) and 'm3u8' not in m:
                    warns.append(m)
                if 'Retrying (' in m:
                    return
                log('yt-dlp 提示：' + safe_error(m)[:300])

            def error(self, m):
                log('yt-dlp 错误：' + safe_error(m)[:500])

        o = {'quiet': True, 'no_warnings': False, 'logger': L(), 'noplaylist': True,
             # 播放器脚本缓存，代理断线时可复用上次下载成功的脚本
             'cachedir': str(self.data_dir / '.cache' / 'yt-dlp'),
             'socket_timeout': 15, 'retries': 8, 'fragment_retries': 8, 'extractor_retries': 3,
             'file_access_retries': 5, 'continuedl': True, 'http_chunk_size': 1 << 20,
             'concurrent_fragment_downloads': 1, 'sleep_interval_requests': 1,
             'skip_unavailable_fragments': False,
             'js_runtimes': {'deno': {}}}
        if proxy:
            o['proxy'] = proxy
        if use_cookies and self.has_cookies():
            o['cookiefile'] = str(self.cookie_file)
        pot = self.settings.get('pot_url')
        if pot:
            o['extractor_args'] = {'youtubepot-bgutilhttp': {'base_url': [pot]}}
        if extra:
            o.update(extra)
        return o

    def extract(self, url, proxy, log, use_cookies=False):
        import yt_dlp
        warns = []
        try:
            with self.session_cookies(self._opts(proxy, use_cookies, log, warns=warns), use_cookies) as options:
                with yt_dlp.YoutubeDL(options) as y:
                    info = y.extract_info(url, download=False)
                    info['_ba_format_warnings'] = warns
                    return info
        except yt_dlp.utils.DownloadError as e:
            msg = str(e)
            if re.search(r"Sign in to confirm|confirm you.re not a bot|LOGIN_REQUIRED|age.restricted|"
                         r"members.only|Join this channel|Private video|inappropriate for some users", msg, re.I):
                raise LoginRequired(msg) from e
            raise BiliError(msg) from e

    def resolve(self, url, log):
        """取信息：先不带 Cookie；遇到需要登录，或格式因反爬缺失时，带 Cookie 重试。
        返回 (info, 是否用了 Cookie, 代理)。"""
        proxy = self.ninja.acquire()
        try:
            try:
                info = self.extract(url, proxy, log)
                # 代理断线会让播放器脚本下载失败，导致部分格式缺失；先换个时机重新解析，最多 3 次
                for i in range(3):
                    if not info.get('_ba_format_warnings'):
                        break
                    log(f'部分格式缺失（多半是代理断线），第 {i + 1} 次重新解析')
                    time.sleep(5 * (i + 1))
                    again = self.extract(url, proxy, log)
                    if _prefer_info(again, info):
                        info = again
                if info.get('_ba_format_warnings') and self.has_cookies():
                    log('部分格式被跳过（可能缺 PO Token 或被限制），改用已保存的 YouTube Cookie 再取一次')
                    try:
                        info2 = self.extract(url, proxy, log, use_cookies=True)
                        if _prefer_info(info2, info):
                            return info2, True, proxy
                    except Exception as e:  # noqa: BLE001
                        log(f'带 Cookie 重试失败，沿用未登录结果：{safe_error(e)}')
                return info, False, proxy
            except LoginRequired:
                if not self.has_cookies():
                    raise
                log('需要登录，改用已保存的 YouTube Cookie 重试')
                return self.extract(url, proxy, log, use_cookies=True), True, proxy
        except Exception as error:
            if proxy and re.search(r'eof|timed out|timeout|reset|connection|SSL|HTTP Error (403|429|502|503)',str(error),re.I):
                self.ninja.report_transfer('youtube', failed=True)
            self.ninja.release()
            raise

    def download(self, info, fmt, outtmpl, proxy, use_cookies, log, progress, check, extra=None):
        import yt_dlp
        from collections import deque
        samples = deque(maxlen=100)

        def hook(d):
            check()
            if d.get('status') == 'downloading':
                done = d.get('downloaded_bytes') or 0
                total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
                spd = d.get('speed') or 0
                if proxy and spd > 0:
                    samples.append(spd)
                progress(f"{done / 1048576:.0f}/{total / 1048576:.0f} MB  {spd / 1048576:.1f} MB/s")

        o = self._opts(proxy, use_cookies, log, {
            'format': fmt, 'outtmpl': outtmpl, 'progress_hooks': [hook],
            'merge_output_format': 'mkv', 'overwrites': False, **(extra or {})})
        try:
            with self.session_cookies(o, use_cookies) as options, yt_dlp.YoutubeDL(options) as y:
                # Do not reuse stale selected URLs/paths in a separate download.
                fresh = copy.deepcopy(info)
                for key in ('requested_formats', 'requested_downloads', 'requested_subtitles',
                            'url', 'format_id', 'format', 'ext', 'protocol', 'filepath', '_filename',
                            '__postprocessors', '__files_to_move', 'requested_entries'):
                    fresh.pop(key, None)
                result = y.process_ie_result(fresh, download=True)
            if proxy and samples:
                import statistics
                self.ninja.report_transfer(getattr(self, 'site', 'youtube'), bps=statistics.median(samples))
            return result
        except Exception as error:
            if proxy and re.search(r'eof|timed out|timeout|reset|connection|SSL|HTTP Error (403|429|502|503)',str(error),re.I):
                self.ninja.report_transfer(getattr(self, 'site', 'youtube'), failed=True)
            raise


def _best_height(info):
    return _best_quality(info)[0]


def _best_quality(info):
    """Return the highest observed (short side, long side, numeric FPS)."""
    qualities = []
    for f in info.get('formats') or []:
        if f.get('vcodec') in (None, 'none') or not f.get('height') or f.get('has_drm') or f.get('protocol')=='mhtml':
            continue
        width, height = f.get('width') or f['height'], f['height']
        qualities.append((min(width, height), max(width, height), _fps(f)))
    return max(qualities or [(0, 0, 0.0)])


def _prefer_info(candidate, current):
    """Prefer a fresh parse without warnings, but never silently lower quality."""
    candidate_warns = bool(candidate.get('_ba_format_warnings'))
    current_warns = bool(current.get('_ba_format_warnings'))
    candidate_quality = _best_quality(candidate)
    current_quality = _best_quality(current)
    if candidate_warns and not current_warns:
        return False
    if current_warns and not candidate_warns:
        return candidate_quality >= current_quality
    return candidate_quality > current_quality


def probe(path):
    p = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                        'stream=codec_type,codec_name,width,height,avg_frame_rate', '-of', 'json', str(path)],
                       capture_output=True, text=True)
    try:
        return json.loads(p.stdout).get('streams', [])
    except ValueError:
        return []


def fps_of(stream):
    try:
        a, b = (stream.get('avg_frame_rate') or '0/1').split('/')
        return float(a) / float(b) if float(b) else 0.0
    except ValueError:
        return 0.0


def remux_mp4(src, dst):
    """MKV 转 MP4（原样复制）。VP9/AV1/Opus 也能放进 MP4，失败时保留 MKV。"""
    p = subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', str(src), '-map', '0:v:0', '-map', '0:a:0?',
                        '-c', 'copy', '-movflags', '+faststart', str(dst)], capture_output=True, text=True)
    if p.returncode:
        Path(dst).unlink(missing_ok=True)
        return False
    return True


_ = shutil
