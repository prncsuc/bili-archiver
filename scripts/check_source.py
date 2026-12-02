"""Validate the public-source allowlist and detect local deployment leftovers."""
import ast
from pathlib import Path
import re
from publish_github import source_files

files=source_files()
for name,data in files.items():
    if name.endswith('.py'):ast.parse(data.decode('utf-8'),filename=name)
    if name.startswith('app/') and re.search(rb'(?:192\.168\.\d+\.\d+|/vol\d+/\d+|/nas/)',data):
        raise SystemExit('Local deployment value in public source: '+name)
    if name.endswith('.bat'):data.decode('ascii')
assert '.env.example' in files and '.env' not in files
assert 'Start.bat' in files and 'launcher.py' in files
assert 'app/connections.js' in files
print('Public source checks passed:',len(files),'allowlisted files')
