"""Low-bandwidth, on-demand HLS preview. Originals are only opened for reading.

One bounded encoder serves independent, cacheable two-second segments. Browser
sessions lease work through heartbeats; close, pause, disconnect and expiry cancel
unneeded encoding. Cached segments need no encoding/local-work slot.
"""
from collections import deque
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
from .preview_accel import Acceleration, hardware_command

SEGMENT_SECONDS = 2
PROFILE = '480p-v2-seek2'
DECODE_THREADS = 4
CACHE_LIMIT = 512 * 1024**2
CACHE_TTL = 7 * 86400
LEASE_SECONDS = 60
FRAGMENT_WAIT_SECONDS = 90


class PlaybackError(ValueError):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


class ThermalHold(Exception):
    """Internal signal: retry the same fragment after the thermal guard clears."""


def probe(path):
    try:
        result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
            'format=duration:stream=codec_type,codec_name,profile,pix_fmt,width,height,avg_frame_rate,color_transfer,sample_aspect_ratio',
            '-of', 'json', str(path)], capture_output=True, timeout=20, check=True)
        data = json.loads(result.stdout)
        video = next(s for s in data['streams'] if s.get('codec_type') == 'video')
        duration = float(data['format']['duration'])
        width, height = int(video['width']), int(video['height'])
        if not math.isfinite(duration) or not 0 < duration <= 7 * 86400 or min(width, height) <= 0:
            raise ValueError()
        a, _, b = video.get('avg_frame_rate', '30/1').partition('/')
        fps = float(a) / float(b or 1)
        if not math.isfinite(fps) or fps <= 0:
            fps = 30
        return {'duration': duration, 'width': width, 'height': height, 'fps': min(30, fps),
                'hdr': video.get('color_transfer') in ('smpte2084', 'arib-std-b67'),
                'codec': video.get('codec_name'), 'codec_profile': video.get('profile'), 'pixel_format':video.get('pix_fmt')}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration, TypeError):
        raise PlaybackError('无法读取视频规格，请检查原片是否完整、存储是否在线', 422) from None


def encode_command(source, target, info, index):
    seconds = info.get('segment_seconds', SEGMENT_SECONDS)
    start = index * seconds
    length = min(seconds, info['duration'] - start)
    # Fit both landscape and portrait inside 854x480, preserve aspect, never upscale.
    preset = info.get('preview_profile', {})
    width, height = preset.get('width', 854), preset.get('height', 480)
    bitrate, maxrate = preset.get('bitrate', '550k'), preset.get('maxrate', '650k')
    filters = f"fps={info['fps']},scale=w='min({width},iw)':h='min({height},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    if info['hdr']:
        filters += ',zscale=t=linear:npl=100,format=gbrpf32le,tonemap=tonemap=hable:desat=0,zscale=p=bt709:t=bt709:m=bt709:r=tv'
    filters += ',setsar=1,format=yuv420p'
    return ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
            '-threads', str(DECODE_THREADS), '-filter_threads', '1', '-ss', str(start), '-i', str(source),
            '-t', f'{length:.6f}', '-map', '0:v:0', '-map', '0:a:0?', '-sn', '-dn',
            '-vf', filters, '-r', str(info['fps']), '-c:v', 'libx264', '-threads', '1',
            '-preset', 'veryfast', '-profile:v', 'main', '-b:v', bitrate, '-maxrate', maxrate,
            '-bufsize', maxrate, '-g', str(max(1, round(info['fps'] * 2))), '-keyint_min', '1',
            '-sc_threshold', '0', '-bf', '0', '-c:a', 'aac', '-b:a', '64k', '-ac', '2',
            '-ar', '48000', '-af', 'aresample=async=1:first_pts=0',
            '-output_ts_offset', str(start), '-muxdelay', '0', '-muxpreload', '0',
            '-f', 'mpegts', str(target)]


class Playback:
    def __init__(self, cache, allowed, budget, cache_limit=CACHE_LIMIT):
        self.cache, self.allowed, self.budget = Path(cache), allowed, budget
        self.cache_limit = cache_limit
        self.condition = threading.Condition(threading.RLock())
        self.sessions, self.jobs, self.queue = {}, {}, deque()
        self.thread = None
        self.closed = False
        self.active_process = None
        self.accel = Acceleration()
        self.failed_gpu = {}  # per-source/profile cooldown after a decode failure

    def fingerprint(self, source):
        stat = source.stat()
        profile = 'smooth4-thermal1' if self.accel.device else PROFILE
        return hashlib.sha256(f'{profile}\0{source}\0{stat.st_size}\0{stat.st_mtime_ns}'.encode()).hexdigest()

    def create(self, source):
        source = Path(source).resolve()
        if not self.allowed(source) or not source.is_file():
            raise PlaybackError('原片不存在或存储暂时不可访问', 404)
        key = self.fingerprint(source)
        with self.condition:
            self._expire()
            if len(self.sessions) >= 32:
                raise PlaybackError('预览窗口过多，请关闭暂时不用的预览后重试', 429)
            cached = next((s['info'] for s in self.sessions.values() if s['key'] == key), None)
        info = dict(cached or probe(source))
        info['gpu_mode'] = self.accel.configured_mode(info)
        info['hybrid'] = info['gpu_mode'] is not None
        info['segment_seconds'] = 4 if info['hybrid'] else SEGMENT_SECONDS
        with self.condition:
            self._expire()
            if len(self.sessions) >= 32:
                raise PlaybackError('预览窗口过多，请关闭暂时不用的预览后重试', 429)
            if key != self.fingerprint(source):
                raise PlaybackError('原片已变化，请重新打开预览', 409)
            token = secrets.token_hex(16)
            self.sessions[token] = {'source': source, 'key': key, 'info': info,
                                    'cache_key':hashlib.sha256(f"{key}:{info['segment_seconds']}:{info['hybrid']}".encode()).hexdigest() if self.accel.device else key,
                                    'seen': time.monotonic(), 'active': True, 'revision': 0, 'seek_index': 0}
            return {'id': token, 'url': f'/api/playback/{token}/index.m3u8',
                    'duration': info['duration'], 'profile': '省流预览 · 480P · 最高30帧',
                    'bandwidth': '约0.7 Mbps · 每分钟约5–6 MB', 'hdr': info['hdr'],
                    'segment_seconds': info['segment_seconds'], 'revision': 0,
                    'backend': info['gpu_mode'] or 'cpu',
                    'hardware_status':self.accel.device_error or ('available' if self.accel.device and self.accel.profiles else 'not configured')}

    def _expire(self):
        now = time.monotonic()
        for token, session in list(self.sessions.items()):
            if now - session['seen'] > LEASE_SECONDS:
                del self.sessions[token]

    def _session(self, token):
        self._expire()
        session = self.sessions.get(token)
        if not session:
            raise PlaybackError('预览已关闭或过期，请重新打开', 410)
        source = session['source']
        try:
            valid = self.allowed(source) and self.fingerprint(source) == session['key']
        except OSError:
            valid = False
        if not valid:
            del self.sessions[token]
            self.condition.notify_all()
            raise PlaybackError('原片已移动、删除或变化，请重新打开预览', 410)
        return session

    def touch(self, token, active=True, revision=None):
        with self.condition:
            session = self._session(token)
            self._check_revision(session, revision)
            session.update(seen=time.monotonic(), active=active)
            self.condition.notify_all()
            return {'ok': True, 'backend':self._backend(session['info'],session['key'])}

    @staticmethod
    def _check_revision(session, revision):
        if revision is not None and (type(revision) is not int or revision != session['revision']):
            raise PlaybackError('预览位置已更新', 409)

    def seek(self, token, position, revision):
        with self.condition:
            session = self._session(token)
            if type(position) not in (int, float) or not math.isfinite(position) or not 0 <= position <= session['info']['duration']:
                raise PlaybackError('预览跳转位置无效')
            if type(revision) is not int or not 0 < revision <= 2**31:
                raise PlaybackError('预览跳转序号无效')
            # Out-of-order seek POSTs must never restore an older cursor.
            if revision <= session['revision']:
                raise PlaybackError('预览位置已更新', 409)
            seconds = session['info']['segment_seconds']
            index = min(int(position // seconds), math.ceil(session['info']['duration'] / seconds) - 1)
            session.update(revision=revision, seek_index=index, seen=time.monotonic(), active=True)
            self.condition.notify_all()
            return {'ok': True, 'revision': revision, 'segment': index}

    def stop(self, token):
        with self.condition:
            self.sessions.pop(token, None)
            self.condition.notify_all()
        return {'ok': True}

    def playlist(self, token):
        with self.condition:
            info = self._session(token)['info']; duration, seconds = info['duration'], info['segment_seconds']
        lines = ['#EXTM3U', '#EXT-X-VERSION:3', f'#EXT-X-TARGETDURATION:{seconds}',
                 '#EXT-X-MEDIA-SEQUENCE:0', '#EXT-X-PLAYLIST-TYPE:VOD', '#EXT-X-INDEPENDENT-SEGMENTS']
        for index in range(math.ceil(duration / seconds)):
            length = min(seconds, duration - index * seconds)
            lines += [f'#EXTINF:{length:.6f},', f'/api/playback/{token}/{index}.ts']
        return '\n'.join(lines + ['#EXT-X-ENDLIST', '']).encode()

    def _wanted(self, job):
        self._expire()
        return not self.closed and any(token in self.sessions and self.sessions[token]['active']
                                       and self.sessions[token]['revision'] == revision
                                        for token, revision in job['waiters'])

    def _target(self, cache_key, index, mode, preset):
        if preset is not None:
            cache_key = hashlib.sha256(f"{cache_key}:{mode}:{preset['name']}".encode()).hexdigest()
        folder = self.cache / cache_key
        if self.cache.is_symlink() or folder.is_symlink():
            raise PlaybackError('预览缓存目录不可用', 500)
        return folder / f'{index:06d}.ts'

    def _target_for_session(self, session, index):
        mode = self._backend(session['info'], session['key'])
        preset = self.accel.preview_profile() if self.accel.device else None
        return self._target(session['cache_key'], index, mode, preset)

    @staticmethod
    def _cached(target):
        if not target.is_symlink() and target.is_file() and target.stat().st_size:
            os.utime(target, None)
            return target.read_bytes()
        return None

    def segment(self, token, index, disconnected=lambda: False, revision=None):
        with self.condition:
            session = self._session(token)
            self._check_revision(session, revision)
            revision = session['revision']
            waiter = (token, revision)
            if not session['active']:
                raise PlaybackError('预览已暂停', 409)
            if not 0 <= index < math.ceil(session['info']['duration'] / session['info']['segment_seconds']):
                raise PlaybackError('预览片段不存在', 404)
            cached = self._cached(self._target_for_session(session, index))
            if cached is not None:
                return cached
            key = (session['cache_key'], index)
            job = self.jobs.get(key)
            if job is None or job.get('cancelled') or job.get('done'):
                if len(self.jobs) >= 64:
                    raise PlaybackError('预览正在排队，请稍后重试', 429)
                job = {'key': key, 'source_key': session['key'], 'source': session['source'], 'info': session['info'],
                       'waiters': {}, 'done': False, 'error': None}
                self.jobs[key] = job
                if index == session['seek_index']:
                    self.queue.appendleft(job)
                else:
                    self.queue.append(job)
            job['waiters'][waiter] = job['waiters'].get(waiter, 0) + 1
            if self.thread is None:
                self.thread = threading.Thread(target=self._worker, name='preview-encoder', daemon=True)
                self.thread.start()
            self.condition.notify_all()
            deadline = time.monotonic() + FRAGMENT_WAIT_SECONDS
            try:
                while not job['done']:
                    self._check_revision(self._session(token), revision)
                    if not self.sessions[token]['active'] or disconnected():
                        raise PlaybackError('预览已停止', 410)
                    if time.monotonic() > deadline:
                        raise PlaybackError('等待预览超时，可稍后重试；NAS可能正在处理其他任务', 503)
                    self.condition.wait(.2)
                session = self._session(token)
                self._check_revision(session, revision)
                if not session['active'] or disconnected():
                    raise PlaybackError('预览已停止', 410)
                if job['error']:
                    raise job['error']
                return job['data']
            finally:
                job['waiters'][waiter] -= 1
                if not job['waiters'][waiter]:del job['waiters'][waiter]
                self.condition.notify_all()

    def _worker(self):
        while True:
            with self.condition:
                while not self.queue and not self.closed:
                    self.condition.wait(10)
                    self._expire()
                if self.closed:
                    return
                job = self.queue.popleft()
            try:
                while True:
                    session = next((self.sessions[token] for token, _ in job['waiters']
                                    if token in self.sessions), None)
                    if session is None:
                        raise PlaybackError('预览已停止', 410)
                    target = self._target_for_session(session, job['key'][1])
                    cached = self._cached(target)
                    if cached is not None:
                        job['data'] = cached
                        break
                    try:
                        job['data'] = self._produce(job, target)
                        break
                    except ThermalHold:
                        # The encoder was reaped and its budget released before this wait.
                        with self.condition:
                            self._check_wanted(job)
                            self.condition.wait(.25)
            except PlaybackError as exc:
                job['error'] = exc
            except Exception:
                job['error'] = PlaybackError('预览生成失败，请检查原片、FFmpeg和缓存目录权限后重试', 502)
            finally:
                with self.condition:
                    job['done'] = True
                    if self.jobs.get(job['key']) is job:del self.jobs[job['key']]
                    self.condition.notify_all()

    def _check_wanted(self, job):
        if not self._wanted(job):
            job['cancelled'] = True
            raise PlaybackError('预览已停止', 410)

    def _check_temperature(self, job):
        if self.accel.device:
            try:
                self.accel.temperature()
            except (ValueError, OSError):
                # Missing/invalid sensors are fail-safe: do not restart GPU work.
                if self._backend(job['info'], job['source_key']) != 'cpu':
                    raise ThermalHold from None

    def _produce(self, job, target):
        mode = self._backend(job['info'], job['source_key'])
        acquired = False
        self.budget.request_preview(1)
        try:
            with self.condition:
                while True:
                    self._check_wanted(job)
                    self._check_temperature(job)
                    if self.budget.enter_preview(hybrid=mode != 'cpu'):
                        acquired = True
                        break
                    self.condition.wait(.1)
                self.cache.mkdir(parents=True, exist_ok=True)
                self.prune()
            return self._encode(job, mode, target)
        finally:
            if acquired:
                self.budget.leave_preview()
            self.budget.request_preview(-1)

    def _encode(self, job, mode, target):
        source = job['source']
        if not self.allowed(source) or self.fingerprint(source) != job['source_key']:
            raise PlaybackError('原片已变化，请重新打开预览', 410)
        info = dict(job['info'])
        preset = self.accel.preview_profile() if self.accel.device else None
        if preset is not None:
            info.update(preview_profile=preset, fps=min(info['fps'], preset['fps']))
        index = job['key'][1]
        # The profile may have changed while this job waited for the single encoder.
        cache_preset = preset if mode != 'cpu' else None
        target = self._target(job['key'][0], index, mode, cache_preset)
        cached = self._cached(target)
        if cached is not None:
            return cached
        if shutil.disk_usage(self.cache).free < 256 * 1024**2:
            raise PlaybackError('预览缓存空间不足，请清理NAS空间后重试', 507)
        target.parent.mkdir(exist_ok=True)
        temp = target.with_suffix('.part')
        try:
            command = encode_command(source, temp, info, index)
            if mode != 'cpu':
                ok = self._run_encoder(hardware_command(command, info, self.accel.device, encode=mode=='vaapi'), job) == 0
                if not ok:
                    self.failed_gpu = {k:v for k,v in self.failed_gpu.items() if v>time.monotonic()}
                    self.failed_gpu[job['source_key']] = time.monotonic()+300
                    print('预览：此源硬解失败，5分钟内使用兼容编码',flush=True)
                    if not self.budget.cpu_fallback_allowed():
                        raise PlaybackError('硬解不可用，正在等待本地处理释放资源，请稍后重试',503)
                    return self._encode(job, 'cpu', target)
            else:
                ok = self._run_encoder(command, job) == 0
            if not ok or not temp.is_file() or not temp.stat().st_size:
                raise PlaybackError('无法生成兼容预览，请检查视频编码或稍后重试', 422)
            if self.fingerprint(source) != job['source_key']:
                raise PlaybackError('原片已变化，请重新打开预览', 410)
            temp.replace(target)
            return target.read_bytes()
        finally:
            temp.unlink(missing_ok=True)

    def _run_encoder(self, command, job):
        def check():
            with self.condition:
                self._check_wanted(job)
            self._check_temperature(job)
        check()
        if shutil.which('nice'):command = ['nice','-n','10',*command]
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.active_process = process
        try:
            deadline = time.monotonic()+60
            while process.poll() is None:
                check()
                with self.condition:self.condition.wait(.1)
                if time.monotonic()>deadline:raise PlaybackError('此位置生成预览较慢，请稍后重试',503)
            with self.condition:
                self._check_wanted(job)
            if process.returncode:
                self._check_temperature(job)
            return process.returncode
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            self.active_process = None

    def _backend(self,info,source_key):
        if not info.get('hybrid') or self.failed_gpu.get(source_key,0)>time.monotonic():return 'cpu'
        return info['gpu_mode'] or 'cpu'

    def prune(self):
        """Delete only our own named cache files; never walk the download roots."""
        files, total, now = [], 0, time.time()
        for folder in self.cache.iterdir():
            if folder.is_symlink() or not folder.is_dir() or not re.fullmatch(r'[a-f0-9]{64}', folder.name):
                continue
            for path in folder.iterdir():
                if path.is_symlink() or not re.fullmatch(r'\d{6}\.(ts|part)', path.name):
                    continue
                stat = path.stat()
                if now - stat.st_mtime > CACHE_TTL or path.suffix == '.part':
                    path.unlink(missing_ok=True)
                else:
                    files.append((stat.st_mtime, path, stat.st_size))
                    total += stat.st_size
            try:
                folder.rmdir()
            except OSError:
                pass
        # Leave room for the next segment (normally under 1 MB).
        for _, path, size in sorted(files):
            if total <= max(0, self.cache_limit - 2 * 1024**2):
                break
            path.unlink(missing_ok=True)
            total -= size

    def close(self):
        with self.condition:
            self.closed = True
            self.sessions.clear()
            self.condition.notify_all()
            process = self.active_process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if self.thread:
            self.thread.join(timeout=5)
