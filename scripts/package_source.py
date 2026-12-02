"""Allowlisted source archive; never copies local data, credentials or NAS history."""
import hashlib
import json
from pathlib import Path
import zipfile
from publish_github import ROOT,source_files

files=source_files()
dist=ROOT/'dist';dist.mkdir(exist_ok=True)
archive=dist/'bili-archiver-source.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for name,data in sorted(files.items()):z.writestr('bili-archiver/'+name,data)
(dist/'SOURCE-MANIFEST.json').write_text(json.dumps({n:hashlib.sha256(b).hexdigest() for n,b in sorted(files.items())},indent=2),encoding='utf-8')
windows=dist/'bili-archiver-windows-x64.zip'
if not windows.is_file():raise SystemExit('Build Windows portable archive before sealing release checksums')
assets=(archive,windows,dist/'SOURCE-MANIFEST.json')
(dist/'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in assets),encoding='utf-8')
print('Source files:',len(files),'source archive bytes:',archive.stat().st_size)
