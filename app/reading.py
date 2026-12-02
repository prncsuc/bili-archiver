"""Read existing subtitle/metadata sidecars without creating or transcoding files."""
import json
import math
import re
from html import unescape
from pathlib import Path

MAX_SUBTITLE = 2_000_000
STAMP = r'(?:\d{1,4}:)?[0-5]\d:[0-5]\d[.,]\d{1,3}'
CUE = re.compile(rf'^({STAMP})\s+-->\s+({STAMP})(?:\s.*)?$')


def seconds(value):
    total=0
    for piece in value.replace(',','.').split(':'):
        total=total*60+float(piece)
    return total


def paragraphs(text):
    result=[];previous=();previous_end=None;current=None
    for block in re.split(r'\n[ \t]*\n',text.replace('\r\n','\n').replace('\r','\n').lstrip('\ufeff')):
        lines=block.splitlines()
        if not lines or lines[0].startswith(('WEBVTT','NOTE','STYLE','REGION')):continue
        for i,line in enumerate(lines[:2]):
            match=CUE.fullmatch(line.strip())
            if match:break
        else:continue
        start,end=map(seconds,match.groups())
        if end<=start:continue
        clean=tuple(s for raw in lines[i+1:] if (s:=' '.join(unescape(re.sub(r'<[^>]*>','',raw)).split())))
        if not clean:continue
        overlap=previous_end is not None and start<=previous_end+.1
        shared=next((n for n in range(min(len(previous),len(clean)),0,-1) if previous[-n:]==clean[:n]),0) if overlap else 0
        fresh=' '.join(clean[shared:]);old=' '.join(previous)
        if overlap and old and not shared and fresh.startswith(old) and (fresh==old or not old[-1:].isascii() or fresh[len(old):len(old)+1]==' '):
            fresh=fresh[len(old):].strip()
        previous,previous_end=clean,end
        if not fresh:continue
        if (current is None or start-current['end']>2.5 or len(current['text'])+len(fresh)>520 or
                len(current['text'])>155 and current['text'].endswith(tuple('。！？.!?…'))):
            current={'start':start,'end':end,'text':fresh};result.append(current)
        else:
            current['text']+=' '+fresh;current['end']=max(current['end'],end)
        if len(result)>=4000:break
    return result


def bounded_read(path, size):
    with path.open('rb') as stream:
        data=stream.read(size+1)
    if len(data)>size:raise ValueError('文件过大，不能在线读取；可下载原文件')
    return data.decode('utf-8-sig',errors='replace')


def chapters(path):
    if not path:return []
    try:data=json.loads(bounded_read(path,4_000_000))
    except (OSError,ValueError):return []
    if not isinstance(data,dict) or not isinstance(data.get('chapters'),list):return []
    rows=[]
    for item in data['chapters'][:500]:
        if not isinstance(item,dict):continue
        start=item.get('start_time');title=item.get('title')
        if type(start) in (int,float) and 0<=start<=864000 and math.isfinite(start) and isinstance(title,str) and title.strip():
            rows.append({'start':start,'title':title.strip()[:300]})
    return sorted(rows,key=lambda row:row['start'])


def read_task(files,videos,track=None):
    tracks=[];chap=[]
    def group(f):
        parts=Path(f['name']).parts
        return parts[0] if len(parts)>1 and re.fullmatch(r'P\d+(?:_.*)?',parts[0]) else ''
    def match_video(f):
        matches=[v for v in videos if group(v)==group(f)]
        return matches[0]['path'] if len(matches)==1 else None
    for f in files:
        if f['kind']=='subtitle' and Path(f['name']).suffix.lower() in ('.srt','.vtt'):
            tracks.append({'name':f['name'],'video':match_video(f)})
        if f['name']=='metadata.json' and len(videos)==1 and not group(videos[0]):
            chap=[{**c,'video':videos[0]['path']} for c in chapters(Path(f['path']))]
    selected=None
    if track is not None:
        selected=next((f for f in tracks if f['name']==track),None)
        if selected is None:raise ValueError('没有找到此任务的字幕')
    body=[]
    if selected:
        f=next(f for f in files if f['name']==selected['name'])
        body=paragraphs(bounded_read(Path(f['path']),MAX_SUBTITLE))
    return {'tracks':tracks,'selected':selected,'chapters':chap,'paragraphs':body}


def markdown(title, rows):
    def escape(text):
        return re.sub(r'([\\`*_{}\[\]()<>#+!|])',r'\\\1', ' '.join(text.split()))
    def stamp(value):
        n=int(value)
        return f'{n//3600:02d}:{n//60%60:02d}:{n%60:02d}'
    return '# '+escape(title)+'\n\n'+'\n\n'.join(f'**{stamp(row["start"])}** {escape(row["text"])}' for row in rows)+'\n'
