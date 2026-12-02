"""Classify failures, apply bounded retry policy, publish durable Hermes work orders.

Transport is deliberately a filesystem outbox. A host-side dispatcher starts Hermes;
publishing a file does NOT mean an agent has accepted or repaired the task.
"""
import json
import os
from pathlib import Path
import re
import tempfile
import time

from .download_errors import safe_error
from .version import VERSION

DELAYS = (60, 300, 900)


def classify(text):
    text = str(text or '').lower()
    # Explicit account/resource/configuration failures must not be retried just
    # because a generic explanatory message also contains the word "connection".
    if any(x in text for x in ('no space left', '磁盘空间不足', '剩余空间不足', '下载目录剩余空间', '不可写', 'permission denied',
                               '只读文件系统', 'read-only file system', '群晖共享')):
        return 'storage', False
    if any(x in text for x in ('sign in to confirm', 'login_required', '需要重新登录', '要求登录',
                               '大会员', 'cookie已过期', 'cookie 已过期', 'cookies are no longer valid',
                               'ninja 令牌', '没有配置 ba_ninja_token')):
        return 'authentication', False
    if any(x in text for x in ('fresh cookies','需要登录或验证','验证码','captcha')):return 'authentication',False
    if any(x in text for x in ('private video', 'video unavailable', 'removed by', 'copyright',
                               'drm', '链接格式', '未找到有效', '分 p 不存在', '没有第',
                               '没有找到 bv', '不支持播放列表', '不一致，请重新预览')):
        return 'unavailable', False
    if '403' in text or 'forbidden' in text:
        return 'access_403', True
    if any(x in text for x in ('429', 'too many requests', '限流')):
        return 'rate_limit', True
    if any(x in text for x in ('eof', 'timed out', 'timeout', '超时', 'connection', 'reset',
                               'temporary failure', 'network', '网络', '断线', '连不上',
                               '502', '503', '504', '500 internal')):
        return 'network', True
    if any(x in text for x in ('unable to extract', 'nsig', 'n challenge', 'signature solving',
                               'requested format is not available', '重新解析后未获得', '部分格式',
                               '跳过了部分格式')):
        return 'extractor', True
    if any(x in text for x in ('ffmpeg', 'conversion failed', '合并失败', '转换失败', '校验失败')):
        return 'processing', False
    return 'unknown', False


def failure_policy(errors, max_retries=2):
    classified = [classify(e) for e in errors]
    category = next((c for c, retry in classified if not retry), classified[0][0] if classified else 'unknown')
    return {'category': category, 'retryable': bool(classified) and all(r for _, r in classified),
            'delays': DELAYS[:max(0, min(3, int(max_retries)))]}


def source_url(text):
    # Keep only public video identity; never export signed CDN links/credentials.
    from .preview import source_link
    try:
        site, url = source_link(text)
        return url
    except Exception:
        return '(无法识别的链接，请从任务 API 获取)'


def build_order(row, errors, category, attempts, limit, clock):
    guidance = {
        'access_403': '检查同画质资源端点、当前代理连通性和下载内核；不要降低画质来伪装修复。',
        'network': '检查代理/网络及资源有效期，修复后对原任务进行一次受控重试。',
        'rate_limit': '检查请求频率，必要时延长等待或降低该平台并发，再对原任务重试。',
        'extractor': '核对下载内核版本与格式解析，必要时更新；验证真实下载结果。',
        'authentication': '需要用户扫码或更新 Cookie/令牌时，明确通知用户；不要读取或输出凭据。',
        'storage': '检查下载目录挂载、权限和空间；不要删除用户文件或绕过既定目录限制。',
        'processing': '核对音视频分片、FFmpeg 和磁盘，保留已有成果，修复后重新执行失败部分。',
        'unavailable': '确认视频是否删除、私有或无访问权限；无法修复时说明具体原因。',
        'unknown': '读取该任务近期日志定位失败原因，先做只读检查，再作范围内可逆修复。',
    }
    return {'schema': 1, 'service': 'bili-archiver', 'app_version': VERSION,
            'task_id': row['id'], 'platform': row.get('platform'),
            'title': safe_error(row.get('title') or '')[:240], 'source': source_url(row.get('url') or ''),
            'state': 'open', 'created_at': clock, 'category': category,
            'auto_attempts': attempts, 'auto_limit': limit,
            'errors': [safe_error(e)[:500] for e in errors][:12],
            'successful_resources': [k for k, v in row.get('results', {}).items() if v.get('status') in ('ok', 'none')],
            'instruction': guidance[category],
            'requested_outcome': '请实际排查并处理，修复后验证原任务成功；无法自动解决时明确报告阻塞项。'}


class RecoveryOutbox:
    def __init__(self, store, events):
        self.store, self.events = store, events
        self.directory = events.path.parent/'bili-archiver-repairs' if events.path else None
        self.last_error = None

    def publish(self):
        if not self.directory:
            return
        for record in self.store.pending_repairs():
            payload = record['payload']
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                fd, temp = tempfile.mkstemp(prefix='.outbox-', dir=self.directory)
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as f:
                        json.dump(payload, f, ensure_ascii=False, indent=2)
                        f.flush()
                        os.fsync(f.fileno())
                        if hasattr(os,'fchmod'):os.fchmod(f.fileno(), 0o644)
                    Path(temp).replace(self.directory/(record['id']+'.json'))
                finally:
                    Path(temp).unlink(missing_ok=True)
                key = 'repair:'+record['id']
                if payload['state'] == 'open':
                    self.events.raise_(key, f'任务 #{payload["task_id"]} 自动处理未解决，已生成 Hermes 排查工单：'
                                       f'{payload["title"]}（{payload["category"]}）', 'warn')
                else:
                    self.events.clear(key, f'任务 #{payload["task_id"]} 已解决或已重新排队')
                self.store.mark_repair_published(record['id'], record['revision'])
                self.last_error = None
            except OSError:
                # A full/offline event mount must never kill the download scheduler.
                self.last_error = '故障工单尚未写入 Hermes 目录，将继续重试发送'
                return

    def status(self):
        dispatcher=None
        if self.directory:
            try:
                data=json.loads((self.directory.parent/'bili-archiver-dispatch-status.json').read_text())
                dispatcher={'checked_at':data.get('checked_at'),'state':data.get('state'),
                            'recent':time.time()-float(data.get('checked_at') or 0)<600}
            except (OSError,ValueError,TypeError,AttributeError):pass
        return {'transport': 'file-outbox', 'configured': bool(self.directory), 'dispatcher':dispatcher,
                'pending': len(self.store.pending_repairs()), 'error': self.last_error,
                'agent_delivery': '由宿主机派单器确认；文件写入不代表 Hermes 已接单'}

    def receipt(self, identifier):
        if not self.directory or not re.fullmatch(r'task-\d+-[a-f0-9]{16}', identifier or ''):
            return None
        try:
            data=json.loads((self.directory.parent/'bili-archiver-receipts'/(identifier+'.json')).read_text())
            return {k:data.get(k) for k in ('state','started_at','finished_at','task_status','summary')}
        except (OSError,ValueError,TypeError,AttributeError):return None
