"""用户设置：保存在 data/settings.json，网页「设置」可改。环境变量只提供初始默认值。

下载目录只能放在允许的根目录之内。BA_ALLOWED_ROOTS 使用系统路径分隔符：
Linux 冒号、Windows 分号。Docker 显示容器内路径；本机版显示本机路径。
"""
import json
import os
import shutil
import threading
import tempfile
from pathlib import Path

ITEMS = ['video', 'audio', 'subtitle', 'danmaku', 'cover', 'comment', 'meta']
FOLDER_VARS = {
    'up': '作者 / 频道名', 'uid': '作者 / 频道 ID', 'title': '视频标题', 'id': '平台视频 ID',
    'pubdate': '发布日期（2026-11-11）', 'year': '发布年', 'month': '发布月', 'date': '下载日期', 'site': '平台名称',
}
DEFAULT_FOLDER = {'bili': 'B站/{up}_{uid}/{title}_{id}', 'youtube': 'YouTube/{up}_{uid}/{title}_{id}',
                  'twitter':'Twitter/{up}_{uid}/{title}_{id}','tiktok':'TikTok/{up}_{uid}/{title}_{id}',
                  'douyin':'抖音/{up}_{uid}/{title}_{id}'}


class SettingsError(ValueError):
    pass


class Settings:
    def __init__(self, data_dir, env):
        self.path = Path(data_dir) / 'settings.json'
        self.lock = threading.Lock()
        roots = [r.strip() for r in (env.get('BA_ALLOWED_ROOTS') or '').split(os.pathsep) if r.strip()]
        self.default_dir = env.get('BA_DOWNLOAD_DIR', str(Path.cwd()/'downloads'))
        self.roots = [Path(r).resolve() for r in (roots or [self.default_dir])]
        self.guarded_roots = [Path(r).resolve() for r in (env.get('BA_MOUNT_GUARDS') or '').split(os.pathsep) if r.strip()]
        self.defaults = {
            'download_dir': self.default_dir,
            'folder_bili': DEFAULT_FOLDER['bili'],
            'folder_youtube': DEFAULT_FOLDER['youtube'],
            'items': ITEMS[:],
            'codec': env.get('BA_CODEC', 'auto'),
            'dynamic': env.get('BA_DYNAMIC_RANGE', 'sdr'),
            'comment_limit': int(env.get('BA_COMMENT_LIMIT', '500')),
            'reply_limit': int(env.get('BA_REPLY_LIMIT', '20')),
            'min_free_gb': int(env.get('BA_MIN_FREE_GB', '20')),
            'pot_url': env.get('BA_POT_URL', ''),
            'concurrency': int(env.get('BA_CONCURRENCY', '2')),
            'concurrency_bili': int(env.get('BA_CONCURRENCY_BILI', env.get('BA_CONCURRENCY','2'))),
            'concurrency_youtube': int(env.get('BA_CONCURRENCY_YOUTUBE', env.get('BA_CONCURRENCY','2'))),
            'concurrency_local': int(env.get('BA_CONCURRENCY_LOCAL','1')),
            'auto_retries': int(env.get('BA_AUTO_RETRIES','2')),
            'preview_volume': 0,
            'proxy_auto_select': True,
            **{'folder_'+p:DEFAULT_FOLDER[p] for p in ('twitter','tiktok','douyin')},
            **{'concurrency_'+p:1 for p in ('twitter','tiktok','douyin')},
        }
        self.data = dict(self.defaults)
        try:
            saved=json.loads(self.path.read_text(encoding='utf-8'))
            self.data.update(saved)
            for site in ('bili','youtube'):
                if 'concurrency' in saved and 'concurrency_'+site not in saved:
                    self.data['concurrency_'+site]=max(1,min(4,int(saved['concurrency'])))
        except (OSError, ValueError):
            pass

    # dict 风格读取，worker 等原有代码用 settings.get(...)
    def get(self, key, default=None):
        return self.data.get(key, default)

    def __getitem__(self, key):
        return self.data[key]

    def public(self):
        d = dict(self.data)
        d['roots'] = [str(r) for r in self.roots]
        d['folder_vars'] = FOLDER_VARS
        d['default_download_dir'] = self.default_dir
        d['disk'] = disk_info(self.download_dir())
        return d

    def download_dir(self):
        return Path(self.data['download_dir'])

    def check_dir(self, path, create=True):
        """校验下载目录：绝对路径、在允许的根目录内、能创建、能写。返回规范化后的 Path。"""
        p = str(path or '').strip()
        if not Path(p).is_absolute():
            raise SettingsError('请填写完整绝对路径，例如 /downloads 或 D:\\Videos')
        target = Path(os.path.normpath(p))
        real = target.resolve()
        if not any(real == r or r in real.parents for r in self.roots):
            raise SettingsError('只能放在这些目录之内：' + '、'.join(str(r) for r in self.roots))
        # 群晖共享断线时，挂载点会变成空目录，写入会落到飞牛系统盘上；用是否为空判断共享是否在线
        for r in self.roots:
            if (real == r or r in real.parents) and r in self.guarded_roots:
                try:
                    empty = not any(r.iterdir())
                except OSError as e:
                    raise SettingsError(f'{r} 读不了（{e.strerror}），共享可能断开了') from e
                if empty:
                    raise SettingsError(f'{r} 是空的，受保护的共享可能未挂载，暂不写入')
        if create:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise SettingsError(f'无法创建目录：{e.strerror}') from e
        if not target.is_dir():
            raise SettingsError('目录不存在')
        try:
            with tempfile.TemporaryFile(dir=target) as probe:
                probe.write(b'ok')
        except OSError as e:
            raise SettingsError(f'目录不可写：{e.strerror}（检查运行账号的文件夹权限）') from e
        return target

    def update(self, changes):
        if not isinstance(changes, dict):
            raise SettingsError('设置必须是对象')
        with self.lock:
            new = dict(self.data)
            if 'download_dir' in changes:
                new['download_dir'] = str(self.check_dir(changes['download_dir']))
            for k in ('folder_bili', 'folder_youtube','folder_twitter','folder_tiktok','folder_douyin'):
                if k in changes:
                    new[k] = check_template(str(changes[k]))
            if 'items' in changes:
                if not isinstance(changes['items'], list):
                    raise SettingsError('下载内容格式不正确')
                items = [i for i in changes['items'] if i in ITEMS]
                if not items:
                    raise SettingsError('默认下载内容至少选一项')
                new['items'] = items
            if 'proxy_auto_select' in changes:
                if type(changes['proxy_auto_select']) is not bool:
                    raise SettingsError('自动选择代理节点需要是开启或关闭')
                new['proxy_auto_select'] = changes['proxy_auto_select']
            if 'codec' in changes:
                if changes['codec'] not in ('auto', 'avc', 'hev', 'av01', 'vp09'):
                    raise SettingsError('编码选项不正确')
                new['codec'] = changes['codec']
            if 'preview_volume' in changes:
                value = changes['preview_volume']
                if type(value) is not int or not 0 <= value <= 100:
                    raise SettingsError('预览默认音量需要是0到100之间的整数')
                new['preview_volume'] = value
            if 'dynamic' in changes:
                if changes['dynamic'] not in ('sdr', 'hdr'):
                    raise SettingsError('HDR 选项不正确')
                new['dynamic'] = changes['dynamic']
            for k, lo, hi in (('comment_limit', 0, 100000), ('reply_limit', 0, 1000), ('min_free_gb', 0, 10000),
                              ('concurrency', 1, 4), ('concurrency_bili',1,4),
                              ('concurrency_youtube',1,4), ('concurrency_local',1,2), ('auto_retries',0,3),
                              ('concurrency_twitter',1,4),('concurrency_tiktok',1,4),('concurrency_douyin',1,4)):
                if k in changes:
                    try:
                        v = int(changes[k])
                    except (TypeError, ValueError) as e:
                        raise SettingsError(f'{k} 需要是数字') from e
                    if not lo <= v <= hi:
                        raise SettingsError(f'{k} 超出范围 {lo}–{hi}')
                    new[k] = v
            # Backwards-compatible callers: legacy limit now sets both independent platforms.
            if 'concurrency' in changes:
                for site in ('bili','youtube'):
                    if 'concurrency_'+site not in changes:new['concurrency_'+site]=new['concurrency']
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps({k: v for k, v in new.items() if k in self.defaults},
                                      ensure_ascii=False, indent=1), encoding='utf-8')
            tmp.replace(self.path)
            self.data = new
            return self.public()

    def list_dirs(self, path):
        """目录浏览：只列允许根目录内的子目录。"""
        if not path:
            return {'path': '', 'parent': None, 'dirs': [str(r) for r in self.roots]}
        real = Path(os.path.normpath(str(path))).resolve()
        if not any(real == r or r in real.parents for r in self.roots):
            raise SettingsError('不在允许的目录内')
        try:
            dirs = sorted(c.name for c in real.iterdir() if c.is_dir() and not c.name.startswith(('.', '@', '#')))
        except OSError as e:
            raise SettingsError(f'无法读取目录：{e.strerror}') from e
        parent = str(real.parent) if real not in self.roots else ''
        return {'path': str(real), 'parent': parent, 'dirs': dirs[:500], 'disk': disk_info(real)}


def check_template(t):
    t = t.strip().strip('/')
    if not t:
        raise SettingsError('文件夹规则不能为空')
    if '..' in t.split('/'):
        raise SettingsError('文件夹规则不能包含 ..')
    if '{id}' not in t:
        raise SettingsError('文件夹规则必须包含 {id}，否则不同视频会混在同一个文件夹')
    try:
        t.format(**{k: 'x' for k in FOLDER_VARS})
    except (KeyError, IndexError, ValueError) as e:
        raise SettingsError(f'文件夹规则里有不认识的变量：{e}') from e
    return t


def render_folder(template, values, safe):
    """按规则生成相对路径；每一级都清理非法字符。"""
    parts = []
    for seg in template.split('/'):
        raw = seg.format(**{k: values.get(k, '') for k in FOLDER_VARS})
        if not raw.strip(' ._'):
            continue  # 变量为空（如没有发布年）时跳过这一级，不生成 untitled
        s = safe(raw)
        if s and s not in ('.', '..'):
            parts.append(s)
    return Path(*parts) if parts else Path(safe(values.get('id', 'video')))


def disk_info(path):
    try:
        u = shutil.disk_usage(path)
        return {'free_gb': round(u.free / 2**30, 1), 'total_gb': round(u.total / 2**30, 1),
                'used_pct': round(100 * (u.total - u.free) / u.total, 1)}
    except OSError:
        return None
