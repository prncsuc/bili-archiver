"""Publish the clean project and release using GITHUB_API_8845, without Git CLI."""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
TAG='v20261201.1'
SOURCE_DIRS=('app','scripts','tests','docs','.github')
SOURCE_FILES=('README.md','LICENSE','THIRD_PARTY_NOTICES.md','CHANGELOG.md','Dockerfile',
              'compose.yaml','requirements.txt','.gitignore','.dockerignore','.env.example',
              'config.example.json','Start.bat','launcher.py')


def load_key(env_file):
    key=os.environ.get('GITHUB_API_8845','')
    if not key and env_file:
        for line in Path(env_file).read_text(encoding='utf-8-sig').splitlines():
            m=re.match(r'^\s*(?:export\s+)?GITHUB_API_8845\s*=\s*(.*?)\s*$',line)
            if m:
                value=m[1]
                key=value[1:-1] if len(value)>1 and value[0]==value[-1] and value[0] in ('"',"'") else value.split(' #',1)[0].strip()
                break
    if not key:raise ValueError('GITHUB_API_8845 is unavailable; set it in the chosen .env file')
    return key


def source_files():
    result={}
    for folder in SOURCE_DIRS:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and not p.is_symlink() and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.pyo'):
                result[p.relative_to(ROOT).as_posix()]=p.read_bytes()
    for name in SOURCE_FILES:
        p=ROOT/name
        if p.is_file():result[name]=p.read_bytes()
    for name,data in result.items():
        if len(data)>4_000_000:raise ValueError('Unexpected large source file: '+name)
        if name.endswith(('.sqlite','.db')) or name in ('.env','config.json'):
            raise ValueError('Runtime file in source list: '+name)
        if re.search(rb'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})',data):
            raise ValueError('Possible credential in source: '+name)
    return result


class GitHub:
    def __init__(self,key):
        self.key=key
        self.last_write=0.0
        self.headers={'Authorization':'Bearer '+key,'Accept':'application/vnd.github+json',
                      'User-Agent':'bili-archiver-publisher','X-GitHub-Api-Version':'2022-11-28'}
    def api(self,path,body=None,method=None,missing=False,empty=False):
        if body is not None or method in ('PATCH','PUT','DELETE'):
            delay=1.0-(time.monotonic()-self.last_write)
            if delay>0:time.sleep(delay)
            self.last_write=time.monotonic()
        req=urllib.request.Request('https://api.github.com'+path,
            data=None if body is None else json.dumps(body).encode(),
            headers={**self.headers,'Content-Type':'application/json'},method=method)
        try:
            with urllib.request.urlopen(req,timeout=60) as r:
                raw=r.read();return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            status=error.code
            try:
                raw=error.read(16384)
                headers=error.headers
            finally:error.close()
            if missing and status==404:return None
            if empty and status==409:
                try:message=json.loads(raw).get('message','')
                except (ValueError,AttributeError):message=''
                if message=='Git Repository is empty.':return []
            raise GitHubError(status,method or ('POST' if body is not None else 'GET'),path,raw,headers) from None

    def upload(self,url,file):
        u=urllib.parse.urlsplit(url.split('{',1)[0])
        if u.scheme!='https' or u.hostname!='uploads.github.com':raise ValueError('Unexpected GitHub upload host')
        conn=http.client.HTTPSConnection(u.hostname,timeout=300,context=ssl.create_default_context())
        try:
            conn.putrequest('POST',u.path+'?name='+urllib.parse.quote(file.name))
            for k,v in {**self.headers,'Content-Type':'application/octet-stream','Content-Length':str(file.stat().st_size)}.items():conn.putheader(k,v)
            conn.endheaders()
            with file.open('rb') as f:
                while chunk:=f.read(1024*1024):conn.send(chunk)
            r=conn.getresponse();raw=r.read()
            if r.status not in (200,201):raise ValueError(f'GitHub asset upload returned HTTP {r.status}')
            return json.loads(raw)
        finally:conn.close()


class GitHubError(ValueError):
    """Expose only known GitHub diagnostics and bounded public permission headers."""
    def __init__(self,status,method,path,raw=b'',headers=None):
        self.status=status
        self.method=method
        self.path=path.split('?')[0]
        try:message=json.loads(raw).get('message','')
        except (ValueError,AttributeError):message=''
        known=('Resource not accessible by personal access token',
               'Resource not accessible by integration','Bad credentials',
               'API rate limit exceeded','You have exceeded a secondary rate limit',
               'Repository creation is disabled','Repository creation has been disabled',
               'Git Repository is empty.','Repository access blocked')
        # Never echo arbitrary server text: it may contain credential values.
        reason=next((s for s in known if isinstance(message,str) and message.startswith(s)),None)
        details=[]
        if reason:details.append(reason)
        for name in ('X-Accepted-GitHub-Permissions','X-OAuth-Scopes','X-Accepted-OAuth-Scopes',
                     'X-RateLimit-Remaining','X-RateLimit-Reset','Retry-After'):
            value=(headers or {}).get(name,'')
            if value and len(value)<=500 and re.fullmatch(r'[A-Za-z0-9_=;, .:\-]+',value):
                details.append(name+': '+value)
        super().__init__(f'GitHub {method} {self.path} returned HTTP {status}'+
                         ('; '+'; '.join(details) if details else ''))


def ensure_default_ref(gh,repo,branch,sources):
    """Initialize a genuinely empty repository; never reset an existing branch."""
    path=f'/repos/{repo}/git/ref/heads/{branch}'
    ref=gh.api(path,missing=True,empty=True)
    if ref:return ref
    commits=gh.api(f'/repos/{repo}/commits?per_page=1',empty=True)
    if commits:
        raise ValueError('Default branch is unavailable in a non-empty repository; refusing to initialize it')
    gh.api(f'/repos/{repo}/contents/README.md',{
        'message':'Initialize bili-archiver public repository',
        'content':base64.b64encode(sources['README.md']).decode(),
        'branch':branch},method='PUT')
    ref=gh.api(path,missing=True)
    if not ref:raise ValueError('Initialized repository branch is not ready; rerun the publishing command later')
    return ref


def creation_help(repo,error):
    return (str(error)+'\n'
        'GitHub authentication succeeded, but repository creation was refused.\n'
        'Create a PUBLIC repository in your browser: https://github.com/new\n'
        'Repository: '+repo+' (empty or initialized with README are both supported).\n'
        'Then grant GITHUB_API_8845 access to that repository: Contents=Read and write, '
        'Workflows=Read and write. If it is a classic PAT, use public_repo + workflow.\n'
        'Alternatively, repository creation by a fine-grained PAT requires Administration=write '
        'and an appropriate repository selection. Account policy/rate limits may also refuse creation.\n'
        'Keep the token in your .env, never paste it into chat, and rerun the same publish command.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',type=Path)
    parser.add_argument('--repository',default='bili-archiver')
    parser.add_argument('--check-only',action='store_true')
    args=parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+',args.repository):raise ValueError('Invalid repository name')
    sources=source_files()
    assets=[ROOT/'dist'/name for name in ('bili-archiver-source.zip','bili-archiver-windows-x64.zip','SOURCE-MANIFEST.json','SHA256SUMS')]
    for p in assets:
        if not p.is_file():raise ValueError('Build release assets before publishing: '+p.name)
    manifest=ROOT/'dist/SOURCE-MANIFEST.json'
    expected=json.loads(manifest.read_text())
    actual={p:hashlib.sha256(b).hexdigest() for p,b in sources.items()}
    if expected!=actual:raise ValueError('Source changed after packaging. Rebuild source archive first.')
    for line in (ROOT/'dist/SHA256SUMS').read_text().splitlines():
        sha,name=line.split('  ',1)
        if Path(name).name!=name or hashlib.sha256((ROOT/'dist'/name).read_bytes()).hexdigest()!=sha:
            raise ValueError('Release asset checksum mismatch')
    gh=GitHub(load_key(args.env_file));owner=gh.api('/user')['login'];repo=owner+'/'+args.repository
    current=gh.api('/repos/'+repo,missing=True)
    preexisting=current is not None
    print('GitHub account:',owner,'Repository:',repo,'Public: yes',flush=True)
    if args.check_only:
        print('Source manifest, assets and GitHub authentication passed; no changes made');return
    if current and current.get('private'):
        raise ValueError('Existing repository is private; refusing to change visibility automatically')
    if not current:
        try:
            current=gh.api('/user/repos',{'name':args.repository,'private':False,'auto_init':True,
                'description':'Bilibili / YouTube video archiver with Docker, portable Windows web UI, proxy and optional diagnostic integrations'})
        except GitHubError as error:
            if error.status==403:raise ValueError(creation_help(repo,error)) from None
            raise
    branch=current.get('default_branch','main')
    if current.get('permissions',{}).get('push') is False:
        raise ValueError('Token cannot write this repository. Grant Contents=Read and write and Workflows=Read and write, then rerun.')
    ref=ensure_default_ref(gh,repo,branch,sources)
    head=ref['object']['sha'];commit=gh.api(f'/repos/{repo}/git/commits/{head}')
    tree=gh.api(f'/repos/{repo}/git/trees/{commit["tree"]["sha"]}?recursive=1')
    existing={x['path']:x['sha'] for x in tree['tree'] if x['type']=='blob'}
    # Refuse to overwrite an unrelated repository that happens to have the same name.
    old_readme=gh.api(f'/repos/{repo}/contents/README.md',missing=True)
    if existing and any(p not in ('README.md','LICENSE','.gitignore') for p in existing) and 'app/server.py' not in existing:
        raise ValueError('Existing repository appears unrelated; choose another repository name')
    if preexisting and 'app/server.py' in existing:
        marker=gh.api(f'/repos/{repo}/contents/app/version.py',missing=True)
        if not marker or not old_readme or 'bili-archiver' not in base64.b64decode(old_readme.get('content','')).decode(errors='replace').lower():
            raise ValueError('Existing repository identity cannot be verified; choose another name')
    entries=[]
    for name,data in sorted(sources.items()):
        blob_sha=hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
        if existing.get(name)==blob_sha:continue
        blob=gh.api(f'/repos/{repo}/git/blobs',{'content':base64.b64encode(data).decode(),'encoding':'base64'})
        entries.append({'path':name,'mode':'100644','type':'blob','sha':blob['sha']})
    if entries:
        new_tree=gh.api(f'/repos/{repo}/git/trees',{'base_tree':commit['tree']['sha'],'tree':entries})
        new_commit=gh.api(f'/repos/{repo}/git/commits',{'message':'Release portable Docker and Windows edition with configurable integrations',
            'tree':new_tree['sha'],'parents':[head]})
        gh.api(f'/repos/{repo}/git/refs/heads/{branch}',{'sha':new_commit['sha'],'force':False},method='PATCH')
        head=new_commit['sha']
    # Confirm the exact source blobs exist at the published commit.
    published=gh.api(f'/repos/{repo}/git/trees/{head}?recursive=1')
    published_files={x['path']:x['sha'] for x in published['tree'] if x['type']=='blob'}
    if any(published_files.get(n)!=hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest() for n,b in sources.items()):
        raise ValueError('Published source verification failed')
    release=gh.api(f'/repos/{repo}/releases/tags/{TAG}',missing=True)
    tag_ref=gh.api(f'/repos/{repo}/git/ref/tags/{TAG}',missing=True)
    if tag_ref and tag_ref['object']['sha']!=head:
        raise ValueError('Existing release tag points to another commit; choose a new version instead of overwriting')
    release_body=(ROOT/'docs/release-notes.md').read_text(encoding='utf-8')
    if not release:
        release=gh.api(f'/repos/{repo}/releases',{'tag_name':TAG,'target_commitish':head,'name':'通用版 '+TAG,
            'body':release_body,'draft':True,'prerelease':True})
    present={x['name']:x for x in gh.api(f'/repos/{repo}/releases/{release["id"]}/assets')}
    for asset in assets:
        digest='sha256:'+hashlib.sha256(asset.read_bytes()).hexdigest()
        if asset.name in present:
            if present[asset.name].get('digest')!=digest:raise ValueError('Existing asset differs; refusing overwrite: '+asset.name)
            continue
        print('Uploading',asset.name,asset.stat().st_size,'bytes',flush=True)
        result=gh.upload(release['upload_url'],asset)
        if result.get('digest') and result['digest']!=digest:raise ValueError('Uploaded asset digest differs')
    release=gh.api(f'/repos/{repo}/releases/{release["id"]}',{'draft':False},method='PATCH')
    report={'repository':current['html_url'],'release':release['html_url'],'commit':head,
            'source_files':len(sources),'assets':[p.name for p in assets],'status':'published',
            'windows_runtime_validation':'see GitHub Actions; portable ZIP assembly alone is not a Windows execution test'}
    with (ROOT/'dist/PUBLISH-RESULT.json').open('w',encoding='utf-8') as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('Publish stopped: '+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__),file=sys.stderr)
        sys.exit(1)
