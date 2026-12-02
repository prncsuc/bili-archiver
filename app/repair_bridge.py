"""Fixed maintenance actions invoked inside the app container by the host dispatcher.

Uses the existing authenticated API. No arbitrary command, path or request body
can come from Hermes; retries are bound to the current incident transactionally.
"""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import sys
import urllib.request

from .download_errors import safe_error


def run(incident, action):
    if not re.fullmatch(r'task-\d+-[a-f0-9]{16}',incident):raise ValueError('工单 ID 不合法')
    base='http://127.0.0.1:'+os.environ.get('BA_PORT','8791')
    auth=base64.b64encode((os.environ.get('BA_WEB_USER','me')+':'+os.environ['BA_WEB_PASSWORD']).encode()).decode()
    def call(path, body=None):
        data=json.dumps(body).encode() if body is not None else None
        req=urllib.request.Request(base+path,data=data,headers={'Authorization':'Basic '+auth,'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=25) as response:return json.load(response)
    repair=call('/api/repairs/'+incident)
    task=call('/api/tasks/'+str(repair['task_id']))
    out={'repair_state':repair['state'],'task_id':task['id'],'status':task['status'],
         'recovery_id':task.get('recovery_id'),'version':call('/health').get('version')}
    if action=='state':return out
    if task.get('recovery_id')!=incident or repair['state'] not in ('open','retrying'):
        return {**out,'ok':False,'error':'该工单已关闭或被新的操作替代'}
    if action in ('inspect','diagnostics'):
        service=call('/api/status')
        # Status contains only public fields; still sanitize remote error messages.
        if service.get('ninja',{}):
            service['ninja']['error']=safe_error(service['ninja'].get('error') or '')
        for event in service.get('events',{}).values():event['msg']=safe_error(event.get('msg') or '')
        out.update(error=safe_error(task.get('error') or ''),
                   logs=[{'ts':r['ts'],'msg':safe_error(r['msg'])} for r in task.get('logs',[])[-30:]],
                   resources={k:{'status':v.get('status'),'note':safe_error(v.get('note') or '')}
                              for k,v in task.get('results',{}).items()},
                   service=service)
        if action=='diagnostics':
            settings=call('/api/settings');folder=task.get('folder') or settings.get('download_dir')
            # Paths originate in server task state, not in an agent request.
            path=Path(folder) if folder else None
            if path and path.is_dir():
                out['storage']={'free_bytes':shutil.disk_usage(path).free,'writable':os.access(path,os.W_OK),
                                'files':[{'name':p.name,'bytes':p.stat().st_size}
                                         for p in list(path.iterdir())[:60] if p.is_file() and not p.is_symlink()]}
            out['ffmpeg_available']=bool(shutil.which('ffmpeg'))
            out['ffprobe_available']=bool(shutil.which('ffprobe'))
        return out
    if task['status'] not in ('failed','partial') or repair['state']!='open':
        return {**out,'ok':False,'error':'当前状态不允许修改'}
    if action=='retry':
        return call('/api/tasks/'+str(task['id'])+'/retry',{'from_hermes':True,'recovery_id':incident})
    if action=='kernel-update':return call('/api/kernel/check',{})
    raise ValueError('操作不支持')


if __name__=='__main__':
    try:
        result=run(*sys.argv[1:3])
        # Redact known secret values as well as URLs/header forms, including nested status.
        text=json.dumps(result,ensure_ascii=False)
        for key,value in os.environ.items():
            if any(word in key.upper() for word in ('TOKEN','PASSWORD','SECRET','API_KEY')) and len(value)>=4:
                text=text.replace(value,'[已隐藏]')
        print(text)
    except Exception as exc:
        print(json.dumps({'ok':False,'error':type(exc).__name__}))
        sys.exit(1)
