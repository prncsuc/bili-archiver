"""Pre-switch: exercise the app's actual uncached HLS path against a read-only source."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

from .local_budget import LocalBudget
from .playback import Playback

MAX_START_TCTL = 65.0


class GateError(ValueError):
    """Safe-to-report failure message without source paths or container settings."""


def measure(source, start=132, seconds=60):
    source=Path(source).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='ba-smooth-') as tmp:
        manager=Playback(tmp,lambda p:p==source,LocalBudget())
        try:
            try:
                initial = manager.accel.read_temperature()
            except (OSError, ValueError):
                raise GateError('无法读取 Tctl，未开始供片') from None
            if initial is None:
                raise GateError('无法读取 Tctl，未开始供片')
            if initial > MAX_START_TCTL or manager.accel.hot:
                raise GateError(f'供片前 Tctl {initial:.3f}°C，超过起跑上限 {MAX_START_TCTL:g}°C，未开始供片')
            session=manager.create(source);token=session['id'];step=session['segment_seconds']
            if session['backend'] not in ('hybrid','vaapi') or session['duration']<start+seconds:raise GateError('测试源未走核显或时长不足')
            backend=session['backend']
            durations=[];total_bytes=0;last_end=None
            for i in range(start//step,(start+seconds)//step):
                t=time.monotonic();data=manager.segment(token,i);durations.append(time.monotonic()-t);total_bytes+=len(data)
                if sum(durations)>seconds*.85:raise GateError(f'供片时间超限：{len(durations)}片累计{sum(durations):.2f}秒')
                if manager.touch(token)['backend']!=backend:raise GateError('测试片段退回或切换了后端')
                target=Path(tmp)/'verify.ts';target.write_bytes(data)
                streams=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
                    'stream=codec_type,codec_name,width,height,start_time,duration,avg_frame_rate','-of','json',str(target)],timeout=5))['streams']
                v=next(s for s in streams if s['codec_type']=='video');a=next(s for s in streams if s['codec_type']=='audio')
                pts=float(v['start_time']);length=float(v['duration'])
                if (v['codec_name']!='h264' or a['codec_name']!='aac' or v['height']!=480 or
                    v['avg_frame_rate']!='30/1' or abs(length-step)>.1 or abs(float(a['start_time'])-pts)>.1 or
                    abs(pts-i*step)>.1 or last_end is not None and abs(pts-last_end)>.1):raise GateError('片段时间轴或音画规格异常')
                last_end=pts+length
            # The player can start after the first segment, with no artificial startup reserve.
            if durations[0]>3 or any(sum(durations[1:n])>(n-1)*step for n in range(2,len(durations)+1)):
                raise GateError(f'冷缓存起播或连续供片未通过：首片{durations[0]:.2f}秒，最慢{max(durations):.2f}秒')
            return {'media_seconds':seconds,'segments':len(durations),'encode_wait_seconds':[round(t,3) for t in durations],
                    'total_wait':round(sum(durations),3),'max_wait':round(max(durations),3),'bytes':total_bytes,
                    'Tctl_start':initial,'Tctl_peak':manager.accel.peak,'backend':backend}
        finally:manager.close()
