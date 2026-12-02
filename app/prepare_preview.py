"""Optional portable whole-video preview preparation."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from .playback import probe, encode_command
from .prepared_preview import available, destination


def prepare(source, min_free=256*1024**2):
    target = destination(source)
    if target.parent.is_symlink():
        raise ValueError('预览目录不能是符号链接')
    target.parent.mkdir(exist_ok=True)
    lock = target.parent / '.prepare.lock'
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    temp = None
    try:
        os.close(fd)
        if available(source):
            return target
        info = probe(source)
        if shutil.disk_usage(target.parent).free < min_free + info['duration']*220000:
            raise ValueError('生成预览的可用空间不足')
        fd, name = tempfile.mkstemp(dir=target.parent, suffix='.mp4')
        os.close(fd)
        temp = Path(name)
        command = encode_command(source, str(temp), info, 0)
        command = command[:command.index('-output_ts_offset')] + ['-movflags', '+faststart', str(temp)]
        command[command.index('-t')+1] = str(info['duration'])
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        output = probe(temp)
        if abs(output['duration']-info['duration']) > .5 or destination(source) != target:
            raise ValueError('原片已变化或预览时长校验失败')
        os.link(temp, target)
        return target
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)
