"""Verify portable ZIP members, PE binaries, packaged source and absence of user data."""
import hashlib
import json
from pathlib import Path
import zipfile
from publish_github import ROOT

path=ROOT/'dist/bili-archiver-windows-x64.zip'
with zipfile.ZipFile(path) as z:
    names=z.namelist();prefix='bili-archiver/'
    assert len(names)==len(set(names)), 'duplicate member'
    assert all(n.startswith(prefix) and '..' not in Path(n).parts for n in names)
    for binary in ('runtime/python.exe','runtime/python313.dll','tools/ffmpeg.exe','tools/ffprobe.exe','tools/deno.exe'):
        assert z.read(prefix+binary).startswith(b'MZ'),binary
    assert not any(n.startswith(prefix+p) for n in names for p in ('data/','downloads/','.env','config.json'))
    assert prefix+'licenses/deno-LICENSE.md' in names
    assert any(n.startswith(prefix+'licenses/ffmpeg/') for n in names)
    for name in ('launcher.py','Start.bat','config.example.json','README.md','LICENSE','THIRD_PARTY_NOTICES.md'):
        actual=z.read(prefix+name).replace(b'\r\n',b'\n')
        assert actual==(ROOT/name).read_bytes().replace(b'\r\n',b'\n'),name+' differs from source'
    source=json.loads(z.read(prefix+'BUILD-SOURCE.json'))
    for name,sha in source.items():
        assert hashlib.sha256(z.read(prefix+name)).hexdigest()==sha,name
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==sha,name+' changed after packaging'
    for package in ('yt_dlp','yt_dlp_ejs','segno','requests','pip'):
        assert any(n.startswith(prefix+'runtime/Lib/site-packages/'+package+'/') for n in names),package
    assert prefix+'runtime/Lib/site-packages/socks.py' in names
    assert z.read(prefix+'runtime/python313._pth').decode().splitlines()==['python313.zip','.','Lib/site-packages','..','import site']
    z.read(prefix+'Start.bat').decode('ascii')
    assert z.testzip() is None
print(json.dumps({'archive':path.name,'bytes':path.stat().st_size,'members':len(names),
    'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
    'package_structure':'passed','windows_execution':'requires Windows runner'},indent=2))
