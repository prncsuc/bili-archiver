"""Portable desktop launcher; starts loopback web UI and supervises kernel restarts."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT=Path(__file__).resolve().parent


def load_config(path):
    if not path.exists():return {}
    config=json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(config,dict) or any(not isinstance(k,str) or not k.startswith('BA_') or not isinstance(v,(str,int,bool)) for k,v in config.items()):
        raise ValueError('config.json must contain BA_* settings with string/number values')
    return {k:str(int(v) if isinstance(v,bool) else v) for k,v in config.items()}


def main():
    p=argparse.ArgumentParser();p.add_argument('--no-browser',action='store_true');p.add_argument('--check',action='store_true')
    args=p.parse_args()
    env=dict(os.environ);env.update(load_config(ROOT/'config.json'))
    env.setdefault('BA_HOST','127.0.0.1');env.setdefault('BA_PORT','8791')
    env.setdefault('BA_DATA_DIR',str(ROOT/'data'));env.setdefault('BA_DOWNLOAD_DIR',str(ROOT/'downloads'))
    for key in ('BA_DATA_DIR','BA_DOWNLOAD_DIR'):
        env[key]=str((ROOT/env[key]).resolve())
        Path(env[key]).mkdir(parents=True,exist_ok=True)
    env.setdefault('BA_ALLOWED_ROOTS',env['BA_DOWNLOAD_DIR'])
    env.setdefault('BA_MIN_FREE_GB','2');env.setdefault('BA_AUTO_UPDATE','0')
    env['PYTHONUTF8']='1';env['PYTHONDONTWRITEBYTECODE']='1'
    env['PATH']=str(ROOT/'tools')+os.pathsep+env.get('PATH','')
    import shutil
    required=['ffmpeg','ffprobe','deno']
    missing=[x for x in required if not shutil.which(x,path=env['PATH'])]
    if missing:raise SystemExit('Missing bundled tools: '+', '.join(missing))
    if args.check:
        import yt_dlp,segno
        for exe in required:subprocess.run([shutil.which(exe,path=env['PATH']),'-version' if exe!='deno' else '--version'],check=True,capture_output=True,timeout=15)
        print('Portable runtime and media tools OK');return
    host=env['BA_HOST'];port=int(env['BA_PORT'])
    # Do not silently attach a second launcher to an unrelated service.
    with socket.socket() as test:
        try:test.bind((host,port))
        except OSError:raise SystemExit(f'Port {port} is already in use. Close the other launcher or change BA_PORT in config.json.')
    url=f'http://127.0.0.1:{port}/'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    opened=False
    print('Starting bili-archiver. Keep this window open; Ctrl+C stops it.',flush=True)
    while True:
        child=subprocess.Popen([sys.executable,'-m','app.server'],cwd=ROOT,env=env)
        try:
            for _ in range(120):
                if child.poll() is not None:break
                try:
                    with opener.open(url+'health',timeout=.5) as r:ready=json.load(r).get('ok')
                    if ready:
                        print('Open '+url,flush=True)
                        if not args.no_browser and not opened:webbrowser.open(url);opened=True
                        break
                except (OSError,ValueError):time.sleep(.25)
            else:raise RuntimeError('Service startup timed out')
            code=child.wait()
        except KeyboardInterrupt:
            child.terminate();child.wait(timeout=15);return
        except Exception:
            child.terminate();child.wait(timeout=15);raise
        if code!=3:return code
        print('Restarting after download-kernel update...',flush=True)


if __name__=='__main__':
    sys.exit(main())
