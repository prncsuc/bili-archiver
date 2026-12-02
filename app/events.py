"""事件通知：写到一个 JSON 文件，由 Hermes 的定时通知任务读取后发出。

文件格式（BA_EVENTS_FILE，默认 /data/events.json）：
{
  "service": "bili-archiver",
  "updated_at": "...",
  "open": {"<key>": {"level": "warn|error", "msg": "...", "since": "..."}},   # 当前未解决的问题
  "log": [{"ts": "...", "key": "...", "level": "...", "msg": "..."}]        # 最近 200 条事件（含恢复）
}
同一个 key 的状态变化（出现、恢复）才写入 log，避免重复通知。
"""
import datetime as dt
import json
import os
import threading
from pathlib import Path

_lock = threading.Lock()


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


class Events:
    def __init__(self, path):
        self.path = Path(path) if path else None

    def _load(self):
        try:
            return json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'service': 'bili-archiver', 'open': {}, 'log': []}

    def _save(self, d):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d['updated_at'] = _now()
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
        os.chmod(tmp, 0o644)
        tmp.replace(self.path)

    def raise_(self, key, msg, level='error'):
        if not self.path:
            return
        with _lock:
            d = self._load()
            cur = d['open'].get(key)
            if cur and cur.get('msg') == msg and cur.get('level') == level:
                return
            d['open'][key] = {'level': level, 'msg': msg, 'since': (cur or {}).get('since', _now())}
            if not cur:
                d['log'] = (d['log'] + [{'ts': _now(), 'key': key, 'level': level, 'msg': msg}])[-200:]
            self._save(d)

    def clear(self, key, msg=None):
        if not self.path:
            return
        with _lock:
            d = self._load()
            cur = d['open'].pop(key, None)
            if not cur:
                return
            d['log'] = (d['log'] + [{'ts': _now(), 'key': key, 'level': 'ok',
                                     'msg': msg or ('已恢复：' + cur['msg'])}])[-200:]
            self._save(d)

    def info(self, key, msg):
        if not self.path:
            return
        with _lock:
            d = self._load()
            d['log'] = (d['log'] + [{'ts': _now(), 'key': key, 'level': 'info', 'msg': msg}])[-200:]
            self._save(d)

    def snapshot(self):
        if not self.path:
            return {'open': {}, 'log': []}
        with _lock:
            return self._load()
