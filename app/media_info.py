"""Record facts about saved media, not assumptions from the source page."""
import json
import math
from pathlib import Path

from .version import VERSION


def frame_rate(value):
    try:
        a, _, b = str(value or '0').partition('/')
        number = float(a) / float(b or 1)
        return round(number, 3) if number > 0 and math.isfinite(number) else None
    except (ValueError, ZeroDivisionError):
        return None


def codec_name(codec):
    c = str(codec or '').lower()
    for prefixes, label in [(('avc', 'h264'), 'H.264 / AVC'), (('hev', 'hvc', 'hevc', 'dvh'), 'H.265 / HEVC'),
                            (('av01', 'av1'), 'AV1'), (('vp09', 'vp9'), 'VP9')]:
        if c.startswith(prefixes):
            return label
    return codec or '未知编码'


SUBTITLE_LABELS = {'saved': '已保存外挂字幕', 'none': '本次未获取到字幕',
                   'not_requested': '未选择下载字幕', 'failed': '字幕获取失败',
                   'partial': '字幕部分保存', 'unknown': '字幕状态未记录'}


def subtitle_summary(requested, result=None):
    if not requested:
        return {'state': 'not_requested', 'label': SUBTITLE_LABELS['not_requested'], 'tracks': []}
    result = result or {}
    tracks = result.get('tracks') or []
    if tracks:
        state = 'partial' if result.get('status') == 'failed' else 'saved'
    elif result.get('status') == 'failed':
        state = 'failed'
    elif result.get('status') == 'none':
        state = 'none'
    else:
        # Older tasks only stored a free-form note; do not assume subtitle presence.
        state = 'unknown'
    return {'state': state, 'label': SUBTITLE_LABELS[state], 'tracks': tracks,
            'note': result.get('note', '')}


def write_media_info(folder, media, subtitle_requested, subtitles=None, source=None):
    """Called after subtitle processing; does not rename the media or pretend to embed subtitles."""
    if not media.get('file'):
        return None
    folder = Path(folder)
    file = folder / media['file']
    if not file.is_file():
        return None
    summary = subtitle_summary(subtitle_requested, subtitles)
    info = {'schema': 1, 'app_version': VERSION, 'file': file.name,
            'width': media.get('width'), 'height': media.get('height'),
            'fps': frame_rate(media.get('fps')), 'codec': media.get('codec'),
            'codec_name': codec_name(media.get('codec')), 'container': file.suffix.lstrip('.'),
            'duration_seconds': media.get('duration'), 'size_bytes': file.stat().st_size,
             'audio_codec': media.get('audio_codec'), 'has_audio': media.get('has_audio'),
             'source_fps_raw':media.get('source_fps_raw'),'source_fps':media.get('source_fps'),
             'source_audio_absent':media.get('source_audio_absent'),
            'embedded_subtitles': media.get('embedded_subtitles'), 'subtitles': summary,
            'burned_in_subtitles': 'unknown', 'source': source}
    for name, data in [('media-info.json', json.dumps(info, ensure_ascii=False, indent=2)),
                       ('media-info.txt', '\n'.join([
                           f'文件：{file.name}', f'分辨率：{info["width"]}×{info["height"]}',
                           f'帧率：{info["fps"] or "未记录"} fps', f'视频编码：{info["codec_name"]}',
                           f'封装：{info["container"].upper()}',
                           f'音轨：{info["audio_codec"] or ("源视频无音轨" if info["source_audio_absent"] else "未记录")}',
                           f'字幕：{summary["label"]}',
                           f'内嵌字幕轨：{info["embedded_subtitles"] if info["embedded_subtitles"] is not None else "未记录"}',
                           '外挂字幕在 subtitles/ 中，未烧录进视频；画面自带字幕无法由流信息判断。',
                           f'生成版本：{VERSION}',
                       ])+'\n')]:
        tmp = folder/(name+'.tmp')
        tmp.write_text(data, encoding='utf-8')
        tmp.replace(folder/name)
    return summary
