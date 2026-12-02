"""Lossless normalization of HLS MPEG-TS before Matroska muxing."""
import json
from pathlib import Path
import subprocess
from fractions import Fraction

from .bili import BiliError
from .download_errors import safe_error
from .media_info import frame_rate


def inspect_media(path, count=False):
    cmd=['ffprobe','-v','error']
    if count:cmd+=['-count_packets']
    cmd+=['-show_entries','stream=codec_type,codec_name,width,height,avg_frame_rate,duration,nb_read_packets:'
          'format=format_name,duration','-of','json',str(path)]
    result=subprocess.run(cmd,capture_output=True,text=True)
    if result.returncode:raise BiliError('原始分片检查失败：'+safe_error(result.stderr))
    try:return json.loads(result.stdout)
    except ValueError as exc:raise BiliError('原始分片检查没有返回有效信息') from exc


def video_packets(path):
    result=subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-show_packets','-show_entries',
                           'packet=pts,dts,duration,flags:stream=time_base','-of','json',str(path)],
                          capture_output=True,text=True)
    if result.returncode:raise BiliError('视频时间轴读取失败')
    data=json.loads(result.stdout)
    return data.get('packets') or [],Fraction(data['streams'][0]['time_base'])


def timestamp_plan(packets, time_base):
    """Fill only uniquely determined holes in constant-rate closed GOP timelines.

    B frames mean decoding order is not display order. Never assign PTS=N/fps.
    Every unaffected timestamp is retained, and ambiguity is a hard failure.
    """
    missing=[i for i,p in enumerate(packets) if 'pts' not in p or 'dts' not in p]
    if not missing:return None,packets
    try:
        durations={p.get('duration') for p in packets}
        if len(durations)!=1:raise ValueError('帧间隔不固定')
        step=durations.pop()
        if not isinstance(step,int) or step<=0:raise ValueError('缺少帧间隔')
        offsets={p['dts']-i*step for i,p in enumerate(packets) if 'dts' in p}
        if len(offsets)!=1:raise ValueError('解码时间轴不连续')
        base=offsets.pop()
        keys=[i for i,p in enumerate(packets) if 'K' in p.get('flags','')]
        if not keys or keys[0]!=0:raise ValueError('没有起始关键帧')
        patched=[dict(p) for p in packets];mapping=[]
        for start,end in zip(keys,keys[1:]+[len(packets)]):
            group=packets[start:end];origin=group[0].get('pts')
            if origin is None:raise ValueError('关键帧缺少播放时间')
            known=[p['pts'] for p in group if 'pts' in p]
            slots={origin+i*step for i in range(end-start)}
            holes=slots-set(known)
            absent=[start+i for i,p in enumerate(group) if 'pts' not in p]
            if len(known)!=len(set(known)) or set(known)-slots:raise ValueError('分组时间轴有重叠或不规则间隔')
            if len(absent)!=len(holes) or len(absent)>1:raise ValueError('不能唯一确定缺失播放时间')
            if absent:
                value=holes.pop();patched[absent[0]]['pts']=value;mapping.append((absent[0],value))
        if len(mapping)>2000:raise ValueError('缺失时间戳过多')
        for i,p in enumerate(patched):p.setdefault('dts',base+i*step)
        ordered=sorted(p['pts'] for p in patched)
        if any(b-a!=step for a,b in zip(ordered,ordered[1:])):raise ValueError('分组边界时间轴不连续')
        def expression(items):
            if not items:return 'PTS'
            if len(items)==1:
                i,value=items[0];return f'if(eq(N,{i}),{value},PTS)'
            middle=len(items)//2
            return f'if(lt(N,{items[middle][0]}),{expression(items[:middle])},{expression(items[middle:])})'
        bsf=(f"setts=pts='{expression(mapping)}':dts='if(eq(DTS,NOPTS),{base}+N*{step},DTS)':"
             f'time_base={time_base.numerator}/{time_base.denominator}')
        return bsf,patched
    except (ValueError,TypeError,KeyError) as exc:
        raise BiliError('无法可靠修复 HLS 时间戳：'+str(exc)) from exc


def verify_timestamps(expected, expected_base, actual, actual_base):
    if len(expected)!=len(actual):raise BiliError('时间轴校验失败：视频包数量改变')
    for field in ('pts','dts'):
        try:
            shifts=[p[field]*actual_base-q[field]*expected_base for q,p in zip(expected,actual)]
        except KeyError as exc:raise BiliError('时间轴校验失败：仍有缺失时间戳') from exc
        tolerance=min(max(expected_base,actual_base)*2,Fraction(1,1000))
        if not shifts or max(shifts)-min(shifts)>tolerance:
            raise BiliError('时间轴校验失败：已有帧时间或顺序改变')


def normalize_hls(path, workdir, log, check):
    """Do not use extension: yt-dlp can save MPEG-TS as stream.mp4 with fixup=never.

    Validate packet timing first; repair only unambiguous missing timestamps.
    Keep original parts and validate timing, counts, duration and format afterward.
    No FPS override, transcoding or audio timestamp replacement is allowed here.
    """
    metadata=inspect_media(path)
    if 'mpegts' not in (metadata.get('format') or {}).get('format_name','').split(','):
        return path
    check()
    original=inspect_media(path,count=True)
    packets,time_base=video_packets(path)
    bsf,expected=timestamp_plan(packets,time_base)
    target=Path(workdir)/'hls-normalized.mp4'
    log('HLS 分片实际为 MPEG-TS，先无损整理时间戳，再合并；保留原始分片')
    command=['ffmpeg','-y','-v','error','-copyts','-i',str(path),'-map','0:v:0','-map','0:a:0?','-c','copy']
    if bsf:
        command+=['-bsf:v',bsf]
        log('依据现有解码时间轴和每组唯一缺口补齐缺失播放时间，不修改已有时间戳')
    command+=['-use_editlist','0','-movflags','+faststart',str(target)]
    result=subprocess.run(command,
                          capture_output=True,text=True)
    if result.returncode:
        target.unlink(missing_ok=True)
        raise BiliError('HLS 时间戳整理失败：'+safe_error(result.stderr))
    check()
    fixed=inspect_media(target,count=True)
    actual,actual_base=video_packets(target)
    verify_timestamps(expected,time_base,actual,actual_base)
    before=[s for s in original.get('streams',[]) if s.get('codec_type') in ('video','audio')]
    after=[s for s in fixed.get('streams',[]) if s.get('codec_type') in ('video','audio')]
    try:
        if len(before)!=len(after):raise ValueError('音视频轨数改变')
        for stream in before:
            out=next(s for s in after if s['codec_type']==stream['codec_type'])
            if any(stream.get(k)!=out.get(k) for k in ('codec_name','width','height')):
                raise ValueError('编码或分辨率改变')
            count=int(stream.get('nb_read_packets') or 0)
            if count<=0 or count!=int(out.get('nb_read_packets') or 0):raise ValueError('数据包数量改变')
            if stream['codec_type']=='video':
                fps=frame_rate(stream.get('avg_frame_rate'));actual=frame_rate(out.get('avg_frame_rate'))
                if not fps or not actual or abs(fps-actual)>.1:raise ValueError('视频帧率改变')
                duration=float(stream.get('duration') or original['format'].get('duration') or 0)
                final=float(out.get('duration') or fixed['format'].get('duration') or 0)
                if not duration or abs(duration-final)>max(.1,2/fps):raise ValueError('视频时长改变')
        log('HLS 时间戳整理通过：时间轴、编码、分辨率、帧率、时长和数据包数量核验一致')
    except (KeyError,StopIteration,ValueError,TypeError) as exc:
        target.unlink(missing_ok=True)
        raise BiliError('HLS 时间戳整理校验失败：'+safe_error(exc)) from exc
    return target
