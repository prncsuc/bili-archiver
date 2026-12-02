"""Human-readable resource labels and conservative discovery of finished videos."""
import re
from pathlib import PurePosixPath

VIDEO_SUFFIXES = {'.mp4', '.mkv', '.webm', '.mov', '.m4v', '.avi', '.ts'}
AUDIO_SUFFIXES = {'.m4a', '.mp3', '.aac', '.flac', '.wav', '.ogg', '.opus', '.mka'}


def file_role(name):
    path = PurePosixPath(name.lower())
    parts, stem, suffix = path.parts, path.stem, path.suffix
    if any(p in ('danmaku', 'chat') for p in parts[:-1]) or 'live_chat' in path.name:
        return {'kind': 'danmaku', 'label': '弹幕 / 聊天'}
    if any(p in ('comments', 'comment') for p in parts[:-1]) or stem in ('comments', 'comment'):
        return {'kind': 'comment', 'label': '评论'}
    if 'subtitles' in parts[:-1] or suffix in ('.srt', '.ass', '.vtt', '.lrc', '.ssa'):
        return {'kind': 'subtitle', 'label': '字幕'}
    if stem in ('media-info', 'media_info'):
        return {'kind': 'media_info', 'label': '视频规格说明'}
    if stem == 'manifest':
        return {'kind': 'manifest', 'label': '归档清单'}
    if stem == 'metadata' or path.name.endswith('.info.json'):
        return {'kind': 'metadata', 'label': '视频元数据'}
    if stem == 'description' or path.name.endswith('.description'):
        return {'kind': 'description', 'label': '视频简介'}
    if suffix in ('.jpg', '.jpeg', '.png', '.webp', '.avif'):
        return {'kind': 'cover', 'label': '封面' if stem.startswith(('cover', 'thumbnail')) else '图片'}
    if suffix in AUDIO_SUFFIXES or (suffix == '.webm' and stem.startswith('audio')):
        return {'kind': 'audio', 'label': '音频'}
    if suffix in VIDEO_SUFFIXES:
        return {'kind': 'video', 'label': '视频'}
    return {'kind': 'other', 'label': '其他文件'}


def finished_videos(task, files):
    """Only files actually present; respect result records and Bilibili page subfolders."""
    if task.get('status') != 'done':
        return []
    media_records = [(key, media) for key, media in (task.get('results') or {}).items()
                     if re.fullmatch(r'media(?:P\d+)?', key) and isinstance(media, dict)
                     and media.get('status') == 'ok' and isinstance(media.get('file'), str) and media['file']]
    result = []
    for entry in files:
        if entry.get('kind') != 'video':
            continue
        path = PurePosixPath(entry['name'])
        if any(p.startswith('.') for p in path.parts):
            continue
        matched = False
        for key, media in media_records:
            named = media.get('file')
            if not isinstance(named, str) or not named:
                continue
            page = re.search(r'P(\d+)$', key)
            if page and (not path.parts[:-1] or not re.match(r'P0*' + page[1] + r'(?:_|$)', path.parts[0])):
                continue
            if str(path) == named or path.name == named:
                matched = True
                break
        # Older tasks may lack media.file; a matching media-info sidecar or the
        # original generic final filename is still unambiguous evidence.
        if matched or (not media_records and (entry.get('media') or path.name.lower() in ('video.mp4', 'video.mkv', 'video.webm'))):
            result.append(entry)
    return result
