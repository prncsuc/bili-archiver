"""Disposable UI fixture; no download worker, updater or external integration starts."""
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
temp=tempfile.TemporaryDirectory(prefix='bili-public-ui-')
root=Path(temp.name)
for key in list(os.environ):
    if key.startswith('BA_'):os.environ.pop(key)
os.environ.update(BA_DATA_DIR=str(root/'data'),BA_DOWNLOAD_DIR=str(root/'downloads'),
    BA_ALLOWED_ROOTS=str(root/'downloads'),BA_AUTO_UPDATE='0',BA_MIN_FREE_GB='0',
    BA_HOST='0.0.0.0',BA_PORT='18891')
from app import server
server.client.nav=lambda:{'login':False}
httpd=server.ThreadingHTTPServer(('0.0.0.0',18891),server.H)
print('Isolated public UI fixture: 18891',flush=True)
try:httpd.serve_forever()
finally:httpd.server_close();temp.cleanup()
