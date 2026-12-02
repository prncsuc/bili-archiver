"""下载内核（yt-dlp 及其 YouTube 组件）自动更新。

- 安装到 /data/pylib/<版本>/，current 文件记录正在用的版本；启动时把它放到 sys.path 最前面。
- 定时（默认每 12 小时）或下载出现「内核过旧」类错误时检查 PyPI；有新版就安装到新目录，
  用独立进程导入验证，通过后切换 current，并在空闲时重启进程生效；失败则保留旧版本并通知。
- 保留上一个版本，便于回退。不使用 yt-dlp -U（Python 库安装方式不支持，也不校验）。
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

PACKAGES = ['yt-dlp[default]', 'yt-dlp-ejs', 'bgutil-ytdlp-pot-provider']
STALE_HINTS = ('nsig', 'Signature solving failed', 'n challenge', 'Unable to extract', 'Requested format is not available',
               'Please report this issue', 'Unsupported URL', 'player response', 'jsc')


def lib_root(data_dir):
    return Path(data_dir) / 'pylib'


def activate(data_dir):
    """在导入 yt_dlp 之前调用：把当前版本目录放到 sys.path 最前。"""
    root = lib_root(data_dir)
    cur = root / 'current'
    if cur.exists():
        d = root / cur.read_text().strip()
        if d.is_dir():
            sys.path.insert(0, str(d))
            return d.name
    return None


def installed_version():
    try:
        import yt_dlp.version
        return yt_dlp.version.__version__
    except Exception:  # noqa: BLE001
        return None


def latest_version(timeout=20):
    with urllib.request.urlopen('https://pypi.org/pypi/yt-dlp/json', timeout=timeout) as r:
        return json.load(r)['info']['version']


def _key(v):
    return tuple(int(x) for x in v.replace('-', '.').split('.') if x.isdigit())


class Updater:
    def __init__(self, data_dir, events, log, interval_hours=12, pip_index=None):
        self.data_dir = Path(data_dir)
        self.root = lib_root(data_dir)
        self.events = events
        self.log = log
        self.interval = interval_hours * 3600
        self.pip_index = pip_index
        self.lock = threading.Lock()
        self.pending_restart = False
        self.last_check = 0.0
        self.last_result = ''

    def status(self):
        return {'running': installed_version(), 'latest_checked': self.last_result,
                'last_check': self.last_check, 'pending_restart': self.pending_restart}

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        time.sleep(60)
        while True:
            self.check()
            time.sleep(self.interval)

    def maybe_stale(self, error_text):
        """下载失败时调用：错误像是内核过旧，就立刻检查更新（最多每 30 分钟一次）。"""
        if any(h.lower() in (error_text or '').lower() for h in STALE_HINTS) and time.time() - self.last_check > 1800:
            threading.Thread(target=self.check, daemon=True).start()
            return True
        return False

    def check(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            self.last_check = time.time()
            cur = installed_version()
            try:
                new = latest_version()
            except Exception as e:  # noqa: BLE001
                self.last_result = f'检查失败：{e}'
                self.log(f'内核更新检查失败（网络）：{e}')
                return
            self.last_result = new
            if cur and _key(new) <= _key(cur):
                self.events.clear('ytdlp-update')
                return
            self.log(f'发现 yt-dlp 新版本 {new}（当前 {cur}），开始安装')
            try:
                ok, msg = self._install(new)
            except Exception as error:
                ok, msg = False, '安装异常：'+type(error).__name__
            if ok:
                self.pending_restart = True
                self.events.clear('ytdlp-update')
                self.events.info('ytdlp-update', f'下载内核 yt-dlp 已更新到 {new}（原 {cur}），空闲时自动重启生效')
                self.log(f'yt-dlp {new} 安装并验证通过，空闲时重启生效')
            else:
                self.events.raise_('ytdlp-update', f'下载内核 yt-dlp {new} 更新失败，仍在使用 {cur}：{msg}')
                self.log(f'yt-dlp {new} 更新失败：{msg}')
        finally:
            self.lock.release()

    def _install(self, version):
        target = self.root / version
        tmp = self.root / (version + '.tmp')
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        pkgs = [p.replace('yt-dlp[default]', f'yt-dlp[default]=={version}') for p in PACKAGES]
        cmd = [sys.executable, '-m', 'pip', 'install', '--no-cache-dir', '--disable-pip-version-check',
               '--target', str(tmp), '--upgrade', *pkgs]
        if self.pip_index:
            cmd[4:4] = ['--index-url', self.pip_index]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if p.returncode:
            shutil.rmtree(tmp, ignore_errors=True)
            return False, 'pip 安装失败：' + (p.stderr or p.stdout)[-400:]
        test = subprocess.run([sys.executable, '-c',
                               'import sys; sys.path.insert(0, sys.argv[1]); import yt_dlp, yt_dlp.version;'
                               'from yt_dlp.extractor.youtube import YoutubeIE;'
                               'print(yt_dlp.version.__version__)', str(tmp)],
                              capture_output=True, text=True, timeout=120)
        if test.returncode or test.stdout.strip() != version:
            shutil.rmtree(tmp, ignore_errors=True)
            return False, '新版本导入验证失败：' + (test.stderr or test.stdout)[-300:]
        shutil.rmtree(target, ignore_errors=True)
        tmp.replace(target)
        cur = self.root / 'current'
        old = cur.read_text().strip() if cur.exists() else None
        (self.root / 'current.tmp').write_text(version)
        (self.root / 'current.tmp').replace(cur)
        if old and old != version:
            (self.root / 'previous').write_text(old)
        # 只保留当前和上一个版本
        keep = {version, old}
        for d in self.root.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
        return True, ''

    def rollback(self):
        prev = self.root / 'previous'
        if not prev.exists():
            return False
        v = prev.read_text().strip()
        if not (self.root / v).is_dir():
            return False
        (self.root / 'current').write_text(v)
        self.pending_restart = True
        return True

    def restart_if_idle(self, busy):
        """由 worker 在两个任务之间调用。退出进程，由 Docker 的 restart 策略重新拉起，新内核生效。
        不用 os.execv：监听端口和后台线程会被继承，新进程绑不上端口。"""
        if self.pending_restart and not busy():
            self.log('切换到新下载内核，退出进程等待 Docker 重启')
            os._exit(3)
