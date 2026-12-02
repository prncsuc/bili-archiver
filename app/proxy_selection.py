"""Bounded Ninja media-node selection. Never change routing mode or close connections."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import math
from pathlib import Path
import statistics
import threading
import time
import urllib.request
from urllib.parse import urlsplit


MEDIA_GROUP = '🌍 国外媒体'
PROBE_URL = 'https://www.youtube.com/robots.txt'
# Read a bounded, unsigned target-site response; never persist CDN signed URLs.
LIMIT = 512 * 1024


class SelectionError(RuntimeError):
    pass


class MediaSelector:
    def __init__(self, ninja, settings, path=None, clock=time.time):
        self.ninja, self.settings, self.clock = ninja, settings, clock
        self.path = Path(path) if path else None
        self.lock = threading.RLock()
        self.nodes = {}
        self.cache = {}
        self.held = None
        self.pending_restore = None
        self.state = {'state': 'idle', 'message': '首次使用代理时评估节点'}
        if self.path:
            try:
                data = json.loads(self.path.read_text())
                self.nodes = data.get('nodes', {})
                self.cache = data.get('cache', {})
                self.pending_restore = data.get('restore')
            except (OSError, ValueError):
                pass

    def enabled(self):
        return self.settings.get('proxy_auto_select', True) is True

    def public(self):
        with self.lock:
            return {'enabled': self.enabled(), **copy.deepcopy(self.state)}

    def _status(self, state, message, **extra):
        with self.lock:
            self.state = {'state': state, 'message': message, **extra}

    def _save(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps({'nodes': self.nodes, 'cache': self.cache,
                                      'restore': self.held or self.pending_restore}, ensure_ascii=False))
            tmp.replace(self.path)
        except OSError:
            pass

    def _get(self, path):
        return self.ninja._call('GET', path)

    def _group(self):
        if self._get('/api/mode').get('mode') != 'rule':
            raise SelectionError('当前不是规则模式，沿用现有节点')
        proxies = self._get('/api/nodes').get('proxies') or {}
        group = proxies.get(MEDIA_GROUP) or {}
        if group.get('type') != 'Selector':
            raise SelectionError('未找到可独立选择的国外媒体组，沿用现有节点')
        # Confirm domain rules target the media group. IP/process rules remain
        # owned by Ninja; this does not rewrite or simulate its entire router.
        rules = self._get('/api/rules').get('rules') or []
        for host in ('www.youtube.com', 'rr1.googlevideo.com', 'www.tiktok.com'):
            target = None
            for rule in rules:
                kind, value = rule.get('type'), str(rule.get('payload') or '').lower()
                if rule.get('proxy') == MEDIA_GROUP:
                    # Earlier non-domain rules with the same destination cannot
                    # divert this traffic away from our selected media group.
                    if kind not in ('Domain', 'DomainSuffix', 'DomainKeyword', 'Match'):
                        continue
                if ((kind == 'Domain' and host == value) or
                    (kind == 'DomainSuffix' and (host == value or host.endswith('.' + value))) or
                    (kind == 'DomainKeyword' and value in host) or kind == 'Match'):
                    target = rule.get('proxy')
                    break
                if kind not in ('Domain', 'DomainSuffix', 'DomainKeyword', 'IPCIDR', 'IPCIDR6', 'GeoIP', 'ProcessName'):
                    raise SelectionError('路由包含未核验规则，沿用现有节点')
            if target != MEDIA_GROUP:
                raise SelectionError('目标网站没有使用国外媒体组，沿用现有节点')
        names = [name for name in group.get('all', []) if name in proxies and
                 not proxies[name].get('all') and proxies[name].get('type') not in
                 ('Direct', 'Reject', 'RejectDrop', 'Pass', 'Compatible') and name not in ('DIRECT', 'REJECT')]
        if not names or len(names) > 64:
            raise SelectionError('候选节点为空或超过64个，沿用现有节点')
        return group, names

    def _idle(self):
        data = self._get('/api/connections')
        # Ninja returns null rather than [] when no connections exist.
        if 'connections' not in data or data['connections'] not in (None, []):
            raise SelectionError('其他代理连接仍在使用，稍后空闲时再评估')

    def _select(self, name, expected):
        if self._get('/api/mode').get('mode') != 'rule':
            raise SelectionError('路由模式已改变，停止本轮选择')
        group = (self._get('/api/nodes').get('proxies') or {}).get(MEDIA_GROUP) or {}
        if group.get('now') != expected:
            self.held = None
            self._save()
            raise SelectionError('节点已被手动改变，保留当前选择')
        self._idle()
        if self.held:
            # Journal the intended switch before sending it: a timeout can mean
            # Ninja applied the change but the response did not reach us.
            self.held['selected'] = name
            self._save()
        self.ninja._call('POST', '/api/nodes/select', {'group': MEDIA_GROUP, 'name': name})
        current = (self._get('/api/nodes').get('proxies') or {}).get(MEDIA_GROUP) or {}
        if current.get('now') != name:
            raise SelectionError('节点切换回读不一致')

    def _delay(self, name):
        delays = []
        for _ in range(2):
            try:
                result = self.ninja._call('POST', '/api/nodes/test', {'name': name, 'timeout': 2500})
                delay = float(result.get('delay') or 0)
                if not math.isfinite(delay) or not 0 < delay <= 2500:
                    break
                delays.append(delay)
            except Exception:
                break
        return name, delays

    def _probe(self, site='youtube'):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': self.ninja.proxy, 'https': self.ninja.proxy}))
        speeds = []
        if site == 'tiktok':
            req = urllib.request.Request('https://www.tiktok.com/robots.txt',
                                         headers={'User-Agent': 'Mozilla/5.0', 'Connection': 'close'})
            with opener.open(req, timeout=5) as response:
                if response.status != 200 or not response.read(8192):
                    raise SelectionError('TikTok 可达性检查失败')
        for _ in range(2):
            req = urllib.request.Request(PROBE_URL, headers={'User-Agent': 'Mozilla/5.0', 'Connection': 'close'})
            with opener.open(req, timeout=5) as response:
                if response.status != 200 or b'user-agent:' not in response.read(8192).lower():
                    raise SelectionError('YouTube 可达性检查失败')
            start = time.monotonic()
            req = urllib.request.Request('https://www.youtube.com/', headers={'User-Agent': 'Mozilla/5.0',
                'Connection': 'close', 'Range': f'bytes=0-{LIMIT-1}', 'Accept-Encoding': 'identity'})
            with opener.open(req, timeout=5) as response:
                if response.status not in (200, 206) or urlsplit(response.geturl()).hostname not in ('www.youtube.com', 'youtube.com'):
                    raise SelectionError('传输检查失败')
                chunks = []
                remaining = LIMIT
                while remaining and time.monotonic() - start < 10:
                    chunk = response.read1(min(16384, remaining))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                content = b''.join(chunks)
                count = len(content)
            elapsed = time.monotonic() - start
            if count < 64 * 1024 or elapsed > 10 or b'<html' not in content[:4096].lower():
                raise SelectionError('有效传输样本不足或超时')
            speeds.append(count / max(elapsed, .001))
        return min(speeds)

    def select(self, site='youtube'):
        if not self.enabled() or site not in ('youtube', 'tiktok'):
            self._status('disabled' if not self.enabled() else 'unsupported',
                         '自动选择已关闭' if not self.enabled() else '此平台沿用原代理路由')
            return
        try:
            group, names = self._group()
            self._idle()
            original = group['now']
            if self.pending_restore:
                self.restore()
                if self.pending_restore:
                    raise SelectionError('上次节点恢复仍未完成，沿用当前节点')
                group, names = self._group()
                original = group['now']
            now = self.clock()
            cached = self.cache
            with self.lock:
                cached_ok = (cached.get('site') == site and cached.get('name') in names and
                    0 <= now - cached.get('at', 0) < 1800 and
                    self.nodes.get(cached['name'], {}).get('cooldown', 0) <= now)
            if cached_ok:
                name = cached['name']
                self.held = {'original': original, 'selected': original}
                self._select(name, original)
                self.held['selected'] = name
                self._status('selected', '复用30分钟内的测速结果', node=name, bps=cached['bps'], measured_at=cached['at'])
                return
            self._status('testing', '正在测试节点稳定性', candidates=len(names))
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix='proxy-test') as pool:
                results = list(pool.map(self._delay, names))
            ranked = []
            with self.lock:
                for name, delays in results:
                    st = self.nodes.get(name, {})
                    if len(delays) != 2 or st.get('cooldown', 0) > now:
                        continue
                    jitter = abs(delays[0] - delays[1])
                    score = statistics.mean(delays) + jitter + st.get('failures', 0) * 100
                    ranked.append((score, name))
            ranked.sort()
            shortlist = [name for _, name in ranked[:3]]
            if not shortlist:
                raise SelectionError('没有连续两次连接成功的候选，沿用原节点')
            self.held = {'original': original, 'selected': original}
            measured = []
            for name in shortlist:
                self._status('testing', '正在做限量传输测试', node=name, candidates=len(shortlist))
                self._select(name, self.held['selected'])
                self.held['selected'] = name
                try:
                    bps = self._probe(site)
                    with self.lock:
                        st = self.nodes.get(name, {})
                        failures = st.get('failures', 0)
                        history = st.get('download_bps')
                    effective = min(bps, history) if history else bps
                    measured.append((effective / (1 + failures), bps, name))
                except Exception:
                    with self.lock:
                        self.nodes.setdefault(name, {}).update(cooldown=now + 300)
            if not measured:
                raise SelectionError('候选节点的目标站传输均未通过，恢复原节点')
            _, bps, name = max(measured)
            self._select(name, self.held['selected'])
            self.held['selected'] = name
            with self.lock:
                self.cache = {'name': name, 'bps': bps, 'at': now, 'site': site}
                self._save()
            self._status('selected', '按连接稳定性及候选实测吞吐选择', node=name, bps=bps, measured_at=now)
            self.ninja.log(f'代理自动选择：{name}，限量传输 {bps / 1048576:.2f} MB/s（候选实测，非全网最大带宽）')
        except Exception as exc:
            self.restore()
            # Do not expose unexpected API payloads, proxy credentials or signed URLs.
            msg = str(exc) if isinstance(exc, SelectionError) else '节点评估暂不可用，沿用原代理设置'
            if self.pending_restore:
                msg += '；原节点恢复将在空闲时重试'
            self._status('deferred', msg)
            self._save()
            self.ninja.log(msg)

    def report(self, *, failed=False, bps=None):
        with self.lock:
            if not self.held:
                return
            name = self.held['selected']
            st = self.nodes.setdefault(name, {})
            if failed:
                st['failures'] = min(5, st.get('failures', 0) + 1)
                st['cooldown'] = self.clock() + 300
                self.cache = {}
            elif bps and math.isfinite(bps) and bps > 0:
                st['download_bps'] = .7 * st.get('download_bps', bps) + .3 * bps
            self._save()

    def restore(self):
        held = self.held or self.pending_restore
        self.held = None
        self.pending_restore = None
        if not held or held['original'] == held['selected']:
            self._save()
            return
        try:
            group = (self._get('/api/nodes').get('proxies') or {}).get(MEDIA_GROUP) or {}
            if group.get('now') != held['selected']:
                self._save()
                return  # A user's manual selection takes precedence.
            self._select(held['original'], held['selected'])
            self._save()
            self._status('idle', '本轮结束，已恢复原节点；下次使用时复用测速结果')
        except Exception:
            self.pending_restore = held
            self._save()
            self._status('deferred', '任务已结束，原节点暂未恢复；保留当前连接，等待下次空闲检查')
