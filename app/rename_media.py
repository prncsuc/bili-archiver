"""Offline migration of recorded generic video names. Run with the service stopped."""
import base64
import json
import os
from pathlib import Path
import sqlite3
import time

from .media_names import video_name

GENERIC = {'video.mp4', 'video.mkv', 'video.webm'}


def atomic(path, data):
    temp = path.with_name(path.name + '.rename-tmp')
    with temp.open('xb') as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    temp.replace(path)


def migrate(data, download, roots, apply=False):
    data, download = Path(data), Path(download)
    roots = [Path(p).resolve() for p in roots]
    def allowed(path):
        return not path.is_symlink() and any(path.resolve().is_relative_to(r) for r in roots)
    def read_json(path):
        if not allowed(path) or path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('invalid metadata')
        return json.loads(path.read_text())
    db = sqlite3.connect('file:' + str(data/'tasks.sqlite') + '?mode=rw', uri=True)
    db.row_factory = sqlite3.Row
    report = {'planned': 0, 'renamed': 0, 'skipped': 0, 'skip_reasons': {}, 'applied': False}
    def skip(reason):
        report['skipped'] += 1
        report['skip_reasons'][reason] = report['skip_reasons'].get(reason, 0) + 1
    try:
        db.execute('begin immediate')
        if db.execute("select count(*) from tasks where status in ('queued','running','cancelling')").fetchone()[0]:
            raise ValueError('active tasks')
        plans, changes, updates, manifests = {}, {}, {}, {}
        def change_json(path, value):
            changes[path] = (path.read_bytes(), (json.dumps(value, ensure_ascii=False, indent=2)+'\n').encode())
        for row in db.execute('select id,title,bvid,folder,results from tasks').fetchall():
            if not row['folder']:
                continue
            base = Path(row['folder'])
            if not base.is_absolute():base = download/base
            if not allowed(base) or not base.is_dir():
                skip('folder_unavailable');continue
            results = json.loads(row['results'] or '{}')
            manifest_path = base/'manifest.json'
            try:
                if manifest_path not in manifests:
                    manifests[manifest_path] = read_json(manifest_path) if manifest_path.is_file() else {}
                manifest = manifests[manifest_path]
                pages = {int(p['page']): p for p in manifest.get('pages', [])}
            except (OSError, ValueError, KeyError, TypeError):
                skip('invalid_manifest');continue
            changed = False
            for key, media in results.items():
                if not key.startswith('media') or not isinstance(media, dict) or media.get('file') not in GENERIC:
                    continue
                page = None
                if key.startswith('mediaP'):
                    try:page = pages[int(key[6:])]
                    except (ValueError, KeyError):skip('missing_page_mapping');continue
                folder = base/(page.get('dir') or '.') if page else base
                source = folder/media['file']
                title = manifest.get('title') or row['title']
                identifier = manifest.get('bvid') or manifest.get('id') or row['bvid']
                if not title or not identifier or not allowed(source) or not source.is_file():
                    skip('missing_identity_or_file');continue
                target = folder/video_name(title, identifier, source.suffix,
                    page['page'] if page else None, page.get('part') if page else None)
                if target.exists() or target.is_symlink():
                    skip('destination_exists');continue
                if source in plans and plans[source] != target:
                    raise ValueError('conflicting source metadata')
                sidecar = folder/'media-info.json'
                try:
                    facts = read_json(sidecar) if sidecar.is_file() else None
                    if facts is not None and facts.get('file') != source.name:
                        raise ValueError('sidecar does not match')
                    text = folder/'media-info.txt'
                    if text.exists() and (not allowed(text) or text.stat().st_size > 100000):
                        raise ValueError('invalid text sidecar')
                except (OSError, ValueError, TypeError):
                    skip('invalid_sidecar');continue
                plans[source] = target
                media['file'] = target.name;changed = True
                if facts is not None:
                    facts['file'] = target.name;change_json(sidecar, facts)
                if text.is_file():
                    old_text = text.read_bytes()
                    changes[text] = (old_text, old_text.decode().replace('文件：'+source.name, '文件：'+target.name).encode())
                if page and page.get('file') == source.name:page['file'] = target.name
                if isinstance(manifest.get('results', {}).get(key), dict):
                    manifest['results'][key]['file'] = target.name
            if changed:
                updates[row['id']] = (row['results'], json.dumps(results, ensure_ascii=False))
                if manifest_path.is_file():change_json(manifest_path, manifest)
        if len(set(plans.values())) != len(plans):raise ValueError('destination conflict')
        report['planned'] = len(plans)
        backups = data/'.media-name-backups'
        # Do not continue after an interrupted earlier migration without recovery.
        for old in backups.glob('*/undo.json'):
            if not (old.parent/'complete').exists() and not (old.parent/'rolled-back').exists():
                raise ValueError('unfinished migration journal')
        if not apply or not plans:
            db.rollback();report['applied'] = apply;return report
        backups.mkdir(mode=0o700, exist_ok=True)
        backup = backups/(str(time.time_ns()));backup.mkdir(mode=0o700)
        undo = {'files': [[str(a),str(b)] for a,b in plans.items()],
                'metadata': {str(p):base64.b64encode(v[0]).decode() for p,v in changes.items()},
                'results': {str(k):v[0] for k,v in updates.items()}}
        journal = backup/'undo.json'
        with journal.open('x') as out:
            os.chmod(journal, 0o600);json.dump(undo,out,ensure_ascii=False);out.flush();os.fsync(out.fileno())
        linked, written = [], []
        try:
            # link() is atomic and refuses existing targets; same-directory files
            # do not copy/re-encode video bytes. Retain old links until commit.
            for source,target in plans.items():
                os.link(source,target);linked.append((source,target))
            for path,(_,new) in changes.items():
                atomic(path,new);written.append(path)
            for tid,(_,new) in updates.items():db.execute('update tasks set results=? where id=?',(new,tid))
            db.commit()
        except BaseException:
            db.rollback()
            for path in reversed(written):atomic(path,changes[path][0])
            for _,target in linked:target.unlink()
            (backup/'rolled-back').write_text('ok')
            raise
        for source,target in linked:
            if not os.path.samefile(source,target):raise ValueError('file changed during migration')
            source.unlink()
        (backup/'complete').write_text('ok')
        report.update(renamed=len(plans),applied=True)
        return report
    finally:
        db.close()
