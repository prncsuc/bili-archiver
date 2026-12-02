"""字幕、弹幕、评论的格式转换。"""
import csv
import datetime as dt
import html
import io
import xml.etree.ElementTree as ET


def _ts(sec, sep=','):
    ms = int(round(float(sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}'


def subtitle_to_srt(body):
    out = []
    for i, line in enumerate(body.get('body') or [], 1):
        out.append(f"{i}\n{_ts(line['from'])} --> {_ts(line['to'])}\n{line['content']}\n")
    return '\n'.join(out)


def subtitle_to_txt(body):
    return '\n'.join(line['content'] for line in body.get('body') or []) + '\n'


def _ass_ts(sec):
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f'{h}:{m:02d}:{s:02d}.{cs:02d}'


def danmaku_to_ass(xml_bytes, title, settings=None):
    """XML 弹幕转 ASS：滚动弹幕分轨避让，顶部/底部弹幕居中。"""
    st = settings or {}
    W, H = 1920, 1080
    size = int(st.get('danmaku_font_size', 48))
    dur = float(st.get('danmaku_duration', 10))
    alpha = int(st.get('danmaku_alpha', 0x40))
    area = float(st.get('danmaku_area', 0.8))
    tracks = max(1, int(H * area // (size + 4)))
    root = ET.fromstring(xml_bytes)
    items = []
    for d in root.iter('d'):
        p = (d.get('p') or '').split(',')
        if len(p) < 4 or not d.text:
            continue
        items.append((float(p[0]), int(p[1]), int(p[3]), d.text))
    items.sort()
    scroll_free = [0.0] * tracks
    fixed_free = {4: [0.0] * tracks, 5: [0.0] * tracks}
    lines = []
    for t, mode, color, text in items:
        text = text.replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', ' ')
        c = f'&H{alpha:02X}{color & 0xFF:02X}{(color >> 8) & 0xFF:02X}{(color >> 16) & 0xFF:02X}'
        width = len(text) * size
        if mode in (4, 5):
            free = fixed_free[mode]
            row = next((i for i in range(tracks) if free[i] <= t), None)
            if row is None:
                continue
            free[row] = t + 4
            y = (row * (size + 4) + size) if mode == 5 else (H - row * (size + 4) - 4)
            tag = f'{{\\an{8 if mode == 5 else 2}\\pos({W // 2},{y if mode == 4 else y - size})\\c{c}}}'
            end = t + 4
        else:
            speed = (W + width) / dur
            row = next((i for i in range(tracks) if scroll_free[i] <= t), None)
            if row is None:
                continue
            scroll_free[row] = t + (width + size) / speed
            y = row * (size + 4) + size
            tag = f'{{\\move({W + width // 2},{y},{-width // 2},{y})\\c{c}}}'
            end = t + dur
        lines.append(f'Dialogue: 0,{_ass_ts(t)},{_ass_ts(end)},D,,0,0,0,,{tag}{text}')
    head = f"""[Script Info]
Title: {title}
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: D,Microsoft YaHei,{size},&H{alpha:02X}FFFFFF,&H{alpha:02X}FFFFFF,&H{alpha:02X}000000,&H00000000,1,0,0,0,100,100,0,0,1,1.5,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return head + '\n'.join(lines) + '\n', len(items)


def _time(ts):
    return dt.datetime.fromtimestamp(ts or 0).strftime('%Y-%m-%d %H:%M:%S')


def comments_to_csv(cs):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['rpid', '上级评论', '回复对象', '用户', 'UID', '时间', '点赞', '回复数', '内容'])
    for c in cs:
        w.writerow([c['rpid'], c['parent'] or '', c['reply_to'] or '', c['uname'], c['mid'],
                    _time(c['ctime']), c['like'], c['rcount'], c['message']])
    return buf.getvalue()


def comments_to_html(cs, title):
    subs = {}
    for c in cs:
        if c['parent']:
            subs.setdefault(c['parent'], []).append(c)
    e = html.escape
    parts = []
    for c in cs:
        if c['parent']:
            continue
        parts.append(f"<div class=c><b>{e(c['uname'] or '')}</b> <span>{_time(c['ctime'])} · 赞 {c['like']}"
                     f" · 回复 {c['rcount']}</span><p>{e(c['message'])}</p>")
        for s in subs.get(c['rpid'], []):
            parts.append(f"<div class=r><b>{e(s['uname'] or '')}</b> <span>{_time(s['ctime'])} · 赞 {s['like']}"
                         f"</span><p>{e(s['message'])}</p></div>")
        parts.append('</div>')
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>{e(title)} 评论</title><style>body{{font:15px/1.6 sans-serif;max-width:860px;margin:auto;padding:12px}}"
            f".c{{border-bottom:1px solid #ddd;padding:8px 0}}.r{{margin-left:24px;padding:4px 8px;background:#f6f6f6}}"
            f"span{{color:#888;font-size:12px}}p{{margin:4px 0;white-space:pre-wrap}}</style>"
            f"<h2>{e(title)}</h2>" + ''.join(parts))
