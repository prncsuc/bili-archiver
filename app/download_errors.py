"""Stable, credential-free errors for task UI and retry policy."""
import re


class PartialMediaError(Exception):
    """Some media output is valid although another requested resource failed."""
    def __init__(self, message, result):
        super().__init__(message)
        self.result = dict(result)


def safe_error(error):
    text = re.sub(r'https?://[^\s<>]+', '[资源链接]', str(error))
    text = re.sub(r'(?i)(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+', '[认证已隐藏]', text)
    text = re.sub(r'(?i)(api[_-]?key|password|secret|cookie|authorization|token|sessdata|bili_jct)\s*[:=]\s*\S+', r'\1=[已隐藏]', text)
    text = re.sub(r'sk-[A-Za-z0-9_-]{12,}', '[已隐藏]', text)
    return text[:800]


def retryable(error):
    text = str(error).lower()
    return any(s in text for s in ('403', 'forbidden', '410', 'eof', 'timed out', 'reset',
                                   'requested format is not available', 'connection', '502', '503'))


def explain(error):
    text = str(error).lower()
    if 'unexpected_eof_while_reading' in text or 'connection reset by peer' in text:
        return '连接视频平台时被提前断开（SSL EOF / 连接重置）。请检查代理内核是否运行及当前节点是否可访问目标平台；这类错误本身不能判断 Cookie 已失效。'
    if '403' in text or 'forbidden' in text:
        return '视频服务器拒绝访问（HTTP 403）。已重新解析并重试；请检查代理节点、Cookie 有效性或下载内核更新后重试。账号登录不能保证解除节点限制。'
    if 'conversion failed' in text or 'postprocessing' in text:
        return '音视频合并失败。已保留原始分片；请检查磁盘空间、FFmpeg 日志后重试。不会把不完整文件标记为完成。'
    if 'requested format is not available' in text:
        return '重新解析后未获得原选定格式，已停止下载以避免降画质。请检查网络、账号和下载内核后重试。'
    return safe_error(error)
