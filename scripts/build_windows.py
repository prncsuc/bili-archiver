"""Cross-build a self-contained Windows x64 ZIP (does not need Windows to assemble)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parents[1]
PYTHON_VERSION='3.13.11'
SOURCES={
 'python':('https://www.python.org/ftp/python/3.13.11/python-3.13.11-embeddable-amd64.zip','73a9e5629ebbb91877be94b80b51139b2bbd39f83360b9b2f8a745627919e070'),
 'deno':('https://github.com/denoland/deno/releases/download/v2.9.8/deno-x86_64-pc-windows-msvc.zip','cba84b26e0df5ae7f74fc66b86a95b866872a86292ebd84fa1e959927edd93bf'),
 'ffmpeg':('https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-win64-gpl-8.1.zip','69f58130894c67902d03a475cc3faec8ed621118f803b32a954d430035762264'),
}


def get(url,path,sha=None):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists() and (not sha or hashlib.sha256(path.read_bytes()).hexdigest()==sha):return path
    temp=path.with_suffix('.partial')
    # Large official archives can be slow over a single connection. Each piece
    # must confirm its exact Content-Range; the full archive digest is mandatory.
    if path.name=='ffmpeg.zip' and sha:
        request=urllib.request.Request(url,headers={'User-Agent':'bili-archiver-release/1','Range':'bytes=0-0'})
        with urllib.request.urlopen(request,timeout=45) as r:
            match=re.fullmatch(r'bytes 0-0/(\d+)',r.headers.get('Content-Range',''))
            if r.status!=206 or not match:raise ValueError('Upstream archive does not support verified ranges')
            total=int(match[1]);r.read(1)
        piece_size=2*1024*1024
        pieces=path.parent/('ffmpeg-parts-'+sha[:12]);pieces.mkdir(exist_ok=True)
        def part(start):
            end=min(start+piece_size,total)-1;part_path=pieces/str(start)
            if part_path.is_file() and part_path.stat().st_size==end-start+1:return part_path
            for attempt in range(3):
                try:
                    req=urllib.request.Request(url,headers={'User-Agent':'bili-archiver-release/1','Range':f'bytes={start}-{end}'})
                    with urllib.request.urlopen(req,timeout=60) as response:
                        if response.status!=206 or response.headers.get('Content-Range')!=f'bytes {start}-{end}/{total}':
                            raise ValueError('Archive range mismatch')
                        data=response.read(end-start+2)
                    if len(data)!=end-start+1:raise ValueError('Truncated archive range')
                    part_path.write_bytes(data);return part_path
                except Exception:
                    if attempt==2:raise
        with ThreadPoolExecutor(max_workers=16) as pool:
            parts=list(pool.map(part,range(0,total,piece_size)))
        with temp.open('wb') as f:
            for piece in parts:
                with piece.open('rb') as p:shutil.copyfileobj(p,f)
    else:
        request=urllib.request.Request(url,headers={'User-Agent':'bili-archiver-release/1'})
        with urllib.request.urlopen(request,timeout=90) as r,temp.open('wb') as f:shutil.copyfileobj(r,f)
    if sha and hashlib.sha256(temp.read_bytes()).hexdigest()!=sha:
        temp.unlink();raise ValueError('upstream checksum mismatch: '+path.name)
    temp.replace(path);return path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,default=ROOT.parent/'.release-cache')
    args=parser.parse_args();cache=args.cache;cache.mkdir(parents=True,exist_ok=True)
    stage=ROOT/'build/windows/bili-archiver'
    if stage.exists():shutil.rmtree(stage)
    stage.mkdir(parents=True)
    tools=stage/'tools';tools.mkdir(exist_ok=True)
    runtime=stage/'runtime';runtime.mkdir(exist_ok=True)
    provenance=[]
    for kind,(url,digest) in SOURCES.items():
        print('Fetching '+kind,flush=True)
        file=get(url,cache/(kind+'.zip'),digest)
        provenance.append({'component':kind,'url':url,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()})
        with zipfile.ZipFile(file) as z:
            if kind=='python':
                for n in z.namelist():
                    if n.startswith(('/','\\')) or '..' in Path(n).parts:raise ValueError('Unsafe runtime archive entry')
                z.extractall(runtime)
            elif kind=='deno':(tools/'deno.exe').write_bytes(z.read('deno.exe'))
            else:
                for n in z.namelist():
                    if n.endswith(('/ffmpeg.exe','/ffprobe.exe')):(tools/Path(n).name).write_bytes(z.read(n))
                    elif not n.endswith('/') and ('LICENSE' in n.upper() or n.endswith(('README.txt','README.md'))):
                        dest=stage/'licenses/ffmpeg'/Path(n).name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(z.read(n))
    deno_license=get('https://raw.githubusercontent.com/denoland/deno/v2.9.8/LICENSE.md',cache/'deno-LICENSE.md')
    (stage/'licenses').mkdir(exist_ok=True)
    shutil.copyfile(deno_license,stage/'licenses/deno-LICENSE.md')
    # pip itself is pure Python; run from its verified PyPI wheel on the build host.
    with urllib.request.urlopen('https://pypi.org/pypi/pip/json',timeout=30) as r:meta=json.load(r)
    wheel=next(x for x in meta['urls'] if x['filename'].endswith('.whl'))
    pip=get(wheel['url'],cache/wheel['filename'],wheel['digests']['sha256'])
    env=dict(os.environ,PYTHONPATH=str(pip))
    wheels=ROOT/'build/windows-wheels'
    if wheels.exists():shutil.rmtree(wheels)
    wheels.mkdir(parents=True)
    subprocess.run([sys.executable,'-m','pip','--isolated','download','--dest',str(wheels),'--platform','win_amd64',
        '--python-version','3.13','--implementation','cp','--abi','cp313','--only-binary=:all:',
        '--index-url','https://pypi.org/simple','-r',str(ROOT/'requirements.txt'),'pip'],env=env,check=True)
    packages=runtime/'Lib/site-packages';packages.mkdir(parents=True,exist_ok=True)
    for file in sorted(wheels.glob('*.whl')):
        with zipfile.ZipFile(file) as z:
            for name in z.namelist():
                if name.endswith('/'):continue
                rel=name
                if '.data/' in name:
                    _,tail=name.split('.data/',1)
                    prefix,_,rel=tail.partition('/')
                    if prefix not in ('purelib','platlib'):continue
                dest=packages/rel;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(z.read(name))
        provenance.append({'component':file.name,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()})
    (runtime/'python313._pth').write_text('python313.zip\n.\nLib/site-packages\n..\nimport site\n',encoding='utf-8')
    for folder in ('app','docs'):
        shutil.copytree(ROOT/folder,stage/folder,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for name in ('launcher.py','Start.bat','config.example.json','README.md','LICENSE','THIRD_PARTY_NOTICES.md'):
        shutil.copyfile(ROOT/name,stage/name)
    # ASCII batch file with native newlines for Windows cmd.exe.
    p=stage/'Start.bat';p.write_bytes(p.read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n'))
    (stage/'COMPONENTS.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
    (stage/'BUILD-SOURCE.json').write_text(json.dumps({
        p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
        for folder in ('app','docs') for p in (ROOT/folder).rglob('*')
        if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.pyo')
    },sort_keys=True,indent=2),encoding='utf-8')
    out=ROOT/'dist';out.mkdir(exist_ok=True)
    archive=out/'bili-archiver-windows-x64.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in sorted(stage.rglob('*')):
            if p.is_file():z.write(p,str(p.relative_to(stage.parent)))
    print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}))


if __name__=='__main__':main()
