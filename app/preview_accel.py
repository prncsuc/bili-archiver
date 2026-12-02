"""Preview-only VAAPI decode/scale + x264 encoding. No changes to archive codecs."""
import os
from pathlib import Path
import re
import subprocess
import time


PREVIEW_PROFILES = {
    'normal': {'name':'480p30','width':854,'height':480,'fps':30,'bitrate':'550k','maxrate':'650k'},
    'warm': {'name':'360p24','width':640,'height':360,'fps':24,'bitrate':'320k','maxrate':'380k'},
    'hot': {'name':'270p15','width':480,'height':270,'fps':15,'bitrate':'180k','maxrate':'220k'},
}


def profiles(device):
    if not re.fullmatch(r'/dev/dri/renderD[0-9]+', device):
        raise ValueError('invalid render node')
    p = subprocess.run(['vainfo', '--display', 'drm', '--device', device],
                       env=dict(os.environ,LIBVA_DRIVER_NAME='radeonsi'),
                       capture_output=True, text=True, timeout=6, check=True)
    pairs = re.findall(r'^\s*(VAProfile\w+)\s*:\s*(VAEntrypoint\w+)\s*$', p.stdout+'\n'+p.stderr, re.M)
    if not any(entry == 'VAEntrypointVideoProc' for _, entry in pairs):
        raise ValueError('VAAPI video processing unavailable')
    decoders = {name for name, entry in pairs if entry == 'VAEntrypointVLD'}
    encoders = {name for name, entry in pairs if entry in ('VAEntrypointEncSlice','VAEntrypointEncSliceLP')}
    return {'decoders':decoders,'encoders':encoders,'hardware_h264':'VAProfileH264Main' in encoders}


def profile_for(info):
    if info.get('hdr') or info.get('pixel_format') not in ('yuv420p', 'yuv420p10le'):
        return None
    return {('av1','Main'):'VAProfileAV1Profile0', ('h264','High'):'VAProfileH264High',
            ('h264','Main'):'VAProfileH264Main', ('h264','Constrained Baseline'):'VAProfileH264ConstrainedBaseline',
            ('hevc','Main'):'VAProfileHEVCMain', ('hevc','Main 10'):'VAProfileHEVCMain10',
            ('vp9','Profile 0'):'VAProfileVP9Profile0', ('vp9','Profile 2'):'VAProfileVP9Profile2'}.get(
                (info.get('codec'), info.get('codec_profile')))


def tctl_path():
    for label in Path('/sys/class/hwmon').glob('hwmon*/temp*_label'):
        if (label.parent/'name').read_text().strip() == 'k10temp' and label.read_text().strip() == 'Tctl':
            return label.with_name(label.name.replace('_label', '_input'))
    raise ValueError('k10temp/Tctl unavailable')


class Acceleration:
    def __init__(self):
        self.device = os.environ.get('BA_PREVIEW_RENDER', '')
        self.profiles = {'decoders':set(),'encoders':set(),'hardware_h264':False}
        self.sensor = None
        self.hot = False
        self.peak = None
        self.cool_since = None
        self.band_since = None
        self.thermal_limit = 80.0
        self.recovery_limit = 70.0
        self.thermal_band = 'normal'
        self.device_error = None
        if self.device:
            try:self.sensor = tctl_path()
            except (OSError,ValueError) as e:self.device_error=f'temperature sensor: {type(e).__name__}'
            try:self.profiles = profiles(self.device)
            except (ValueError,OSError,subprocess.SubprocessError) as e:self.device_error=f'VAAPI profile discovery: {type(e).__name__}'

    def read_temperature(self):
        if self.hot:
            self.thermal_band = 'hot'
        try:
            if self.sensor is None:
                if self.device:raise ValueError('k10temp/Tctl unavailable')
                return None
            temp = int(self.sensor.read_text()) / 1000
            if not 0 < temp < 130:raise ValueError('Tctl invalid')
        except (OSError, ValueError):
            self.hot = True
            self.thermal_band = 'hot'
            self.cool_since = self.band_since = None
            raise
        self.peak = temp if self.peak is None else max(temp,self.peak)
        now = time.monotonic()
        if temp >= self.thermal_limit:
            self.hot = True
        if self.hot:
            self.thermal_band = 'hot'
            self.band_since = None
            if temp >= self.recovery_limit:
                self.cool_since = None
            else:
                if self.cool_since is None:self.cool_since = now
                if now - self.cool_since >= 5:
                    self.hot = False
                    self.cool_since = None
        elif temp >= 75 or self.thermal_band == 'normal' and temp >= 70:
            self.thermal_band = 'hot' if temp >= 75 else 'warm'
            self.band_since = None
        elif self.thermal_band != 'normal':
            recovery = 70 if self.thermal_band == 'hot' else 65
            if temp >= recovery:
                self.band_since = None
            else:
                if self.band_since is None:self.band_since = now
                if now - self.band_since >= 5:
                    self.thermal_band = 'warm' if self.thermal_band == 'hot' else 'normal'
                    self.band_since = None
        return temp

    def temperature(self):
        temp=self.read_temperature()
        if self.hot:raise ValueError('Tctl high')
        return temp

    def select(self, info):
        available=self.profiles if isinstance(self.profiles,set) else self.profiles['decoders']
        return bool(self.device and profile_for(info) in available)

    def configured_mode(self,info):
        if not self.device or self.sensor is None or not self.select(info):return None
        hardware=bool(self.profiles.get('hardware_h264')) if isinstance(self.profiles,dict) else False
        return 'vaapi' if hardware else 'hybrid'

    def preview_profile(self):
        return PREVIEW_PROFILES[self.thermal_band]


def hardware_command(cpu, info, device, encode=False):
    cmd = list(cpu)
    at = cmd.index('-ss')
    cmd[at:at] = ['-init_hw_device', 'vaapi=igpu:'+device, '-hwaccel', 'vaapi', '-hwaccel_device', 'igpu',
                  '-hwaccel_output_format', 'vaapi', '-c:v', info['codec']]
    preset=info.get('preview_profile') or {'width':854,'height':480,'fps':info['fps']}
    w, h = min(preset['width'],info['width']), min(preset['height'],info['height'])
    filters = (f"fps={min(info['fps'],preset['fps'])},scale_vaapi=w={w}:h={h}:format=nv12:"
               'force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1')
    cmd[cmd.index('-vf')+1] = filters if encode else filters+',hwdownload,format=nv12,format=yuv420p'
    cmd[cmd.index('-threads')+1] = '2'
    if encode:
        i=cmd.index('-c:v',cmd.index('-i')+2);j=cmd.index('-profile:v')
        cmd[i:j]=['-c:v','h264_vaapi']
        for opt in ('-threads','-preset','-sc_threshold','-keyint_min'):
            if opt in cmd:
                j=cmd.index(opt);del cmd[j:j+2]
    return cmd
