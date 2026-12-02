"""Exercise the unpacked portable runtime on a real Windows runner."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

root=Path(sys.argv[1]).resolve()
python=root/'runtime/python.exe'
subprocess.run([str(python),str(root/'launcher.py'),'--check'],cwd=root,check=True,timeout=60)
with tempfile.TemporaryDirectory() as temp:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=dict(os.environ,BA_PORT=str(port),BA_HOST='127.0.0.1',BA_AUTO_UPDATE='0',
        BA_DATA_DIR=str(Path(temp)/'data'),BA_DOWNLOAD_DIR=str(Path(temp)/'downloads'),
        BA_ALLOWED_ROOTS=str(Path(temp)/'downloads'),BA_WEB_PASSWORD='',PYTHONUTF8='1',
        PATH=str(root/'tools')+os.pathsep+os.environ.get('PATH',''))
    proc=subprocess.Popen([str(python),'-m','app.server'],cwd=root,env=env)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base=f'http://127.0.0.1:{port}'
    def call(path,body=None):
        req=urllib.request.Request(base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        with opener.open(req,timeout=5) as r:return r.read()
    try:
        for _ in range(120):
            if proc.poll() is not None:raise RuntimeError('server exited')
            try:
                assert json.loads(call('/health'))['ok'];break
            except OSError:time.sleep(.25)
        else:raise RuntimeError('server did not start')
        assert b'connections.js' in call('/')
        settings=json.loads(call('/api/settings',{'download_dir':str(Path(temp)/'downloads/测试')}))
        assert Path(settings['download_dir']).is_dir()
        result=json.loads(call('/api/connections',{'proxy_url':'http://localhost:7890','llm_api_key':'fixture-only'}))
        assert result['llm_api_key_configured'] and 'fixture-only' not in json.dumps(result)
        call('/api/connections',{'proxy_url':'','llm_api_key':''})
        media=Path(temp)/'fixture.mp4'
        subprocess.run([str(root/'tools/ffmpeg.exe'),'-y','-v','error','-f','lavfi','-i','color=s=128x72:r=30','-t','1','-c:v','libx264',str(media)],check=True,timeout=30)
        print('Windows portable smoke: startup, page, directories, configuration, FFmpeg passed')
    finally:
        proc.terminate();proc.wait(timeout=15)
