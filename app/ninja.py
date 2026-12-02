"""Ninja 代理控制：按需启动内核，只停自己启动的。

令牌 BA_NINJA_TOKEN 是 Ninja 管理页的 webui_token。节点控制只使用国外媒体组。
"""
import json
import threading
import time
import urllib.error
import urllib.request


class NinjaError(Exception):
    pass


class Ninja:
    def __init__(self, api, token, proxy, idle_stop=300, log=print):
        self.api = (api or '').rstrip('/')
        self.token = token or ''
        self.proxy = proxy or ''
        self.idle_stop = idle_stop
        self.log = log
        self.lock = threading.Lock()
        self.users = 0
        self.started_by_us = False
        self.started_at = 0.0
        self.last_release = 0.0
        self._watch = None
        self.selector = None

    @property
    def configured(self):
        return bool(self.proxy)

    @property
    def controllable(self):
        return bool(self.api and self.token)

    def _call(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else (b'' if method == 'POST' else None)
        req = urllib.request.Request(self.api + path, method=method, data=data,
                                     headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise NinjaError('Ninja 令牌无效或已过期，请更新 BA_NINJA_TOKEN') from e
            raise NinjaError(f'Ninja 接口 {path} 返回 {e.code}') from e
        except OSError as e:
            raise NinjaError(f'连不上 Ninja 管理接口：{e}') from e
        try:
            return json.loads(body or b'{}')
        except ValueError:
            return {}

    def running(self):
        return bool(self._call('GET', '/api/kernel/status').get('running'))

    def proxy_works(self, url='https://www.youtube.com/generate_204', tries=3):
        from .network import opener as make_opener
        opener = make_opener(self.proxy)
        for _ in range(tries):
            try:
                with opener.open(url, timeout=15) as r:
                    if r.status in (200, 204):
                        return True
            except OSError:
                time.sleep(2)
        return False

    def configure_selection(self, settings, path=None):
        from .proxy_selection import MediaSelector
        self.selector = MediaSelector(self, settings, path)

    def selection_status(self):
        return self.selector.public() if self.selector else {'enabled': False}

    def report_transfer(self, site='youtube', *, failed=False, bps=None):
        if self.selector and site in ('youtube', 'tiktok'):
            self.selector.report(failed=failed, bps=bps)

    def _select(self, site):
        if self.selector and self.controllable:
            self.selector.select(site)

    def acquire(self, site='youtube'):
        """确保代理可用。没配置 Ninja 时直接返回空字符串（直连）。"""
        if not self.configured:
            return ''
        with self.lock:
            self.users += 1
            try:
                # Ordinary proxy mode needs only an address. Target requests
                # report connectivity failures; no Ninja health check required.
                if not self.controllable:
                    return self.proxy
                if self.users > 1:
                    # Another download/preview already holds the same proxy lease.
                    return self.proxy
                # 这个代理偶尔会断一次连接，试两次再判断不通
                if self.proxy_works(tries=2):
                    self._forget_if_not_ours()
                    self._select(site)
                    return self.proxy
                if not self.controllable:
                    raise NinjaError('代理不可用，且没有配置 BA_NINJA_TOKEN，无法自动启动 Ninja 内核')
                if not self.running():
                    self.log('启动 Ninja 内核')
                    self._call('POST', '/api/kernel/start')
                    self.started_by_us = True
                    self.started_at = time.time()
                # Node selection can recover a running kernel whose current node is down.
                self._select(site)
                for _ in range(15):
                    time.sleep(2)
                    if self.proxy_works(tries=1):
                        return self.proxy
                raise NinjaError('Ninja 内核已启动，但代理 30 秒内仍不可用')
            except Exception:
                self.users -= 1
                self.last_release = time.time()
                if self.users == 0 and self.selector:
                    self.selector.restore()
                if self.users == 0 and (self.started_by_us or (self.selector and self.selector.pending_restore)):
                    self._watch_idle()
                raise

    def set_proxy(self, value):
        with self.lock:
            if self.users:
                raise ValueError('仍有解析或下载在使用代理，请等待任务空闲后修改')
            self.proxy=value

    def _watch_idle(self):
        if not self._watch or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._idle_stop, daemon=True)
            self._watch.start()

    def _forget_if_not_ours(self):
        """内核在运行，但不是本服务这一轮启动的（用户手动停过又自己开了），以后就不归我们停。"""
        if not self.started_by_us or not self.controllable:
            return
        try:
            st = self._call('GET', '/api/kernel/status')
        except NinjaError:
            return
        started = st.get('started_at') or ''
        # Ninja 返回 RFC3339 时间；和我们启动的时间差超过 2 分钟，说明是别人重启的
        try:
            import datetime as dt
            ts = dt.datetime.fromisoformat(started.replace('Z', '+00:00')).timestamp()
        except ValueError:
            return
        if abs(ts - getattr(self, 'started_at', 0)) > 120:
            self.log('Ninja 内核已被手动重启，本服务不再负责停止')
            self.started_by_us = False

    def release(self):
        if not self.configured:
            return
        with self.lock:
            self.users = max(0, self.users - 1)
            self.last_release = time.time()
            if self.users == 0 and self.selector:
                self.selector.restore()
            if self.users == 0 and (self.started_by_us or (self.selector and self.selector.pending_restore)):
                self._watch_idle()

    def _idle_stop(self):
        try:
            while True:
                time.sleep(15)
                with self.lock:
                    if self.users:
                        continue
                    if time.time() - self.last_release < self.idle_stop:
                        continue
                    if self.selector and self.selector.pending_restore:
                        self.selector.restore()
                        if self.selector.pending_restore:
                            continue
                    if self.started_by_us:
                        self._forget_if_not_ours()
                    if self.started_by_us:
                        try:
                            self._call('POST', '/api/kernel/stop')
                            self.log('空闲超时，已停止本服务启动的 Ninja 内核')
                        except NinjaError as e:
                            self.log(f'停止 Ninja 内核失败：{e}')
                            continue
                        self.started_by_us = False
                    self._watch = None
                    return
        finally:
            with self.lock:
                if self._watch is threading.current_thread():
                    self._watch = None
