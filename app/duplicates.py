"""Match download requests to existing videos, at the selected Bilibili page level."""
from collections import defaultdict
from pathlib import PurePosixPath
import re
import threading
from urllib.parse import parse_qs, urlsplit

from .platforms import platform_of


def identity(url, opts, saved=None):
    site = platform_of(url)
    source = urlsplit(url)
    identifier = saved or (opts.get('preview') or {}).get('id')
    if site == 'twitter':  # A post can link to different videos.
        post = re.search(r'/status/(\d+)(/video/[1-4])?/?$', source.path)
        if post:
            return site, post[1] + (post[2] or '')
    if not identifier:
        if site == 'bili':
            match = re.fullmatch(r'(?:/video/)?(BV[A-Za-z0-9]{10}|av\d+)/?', source.path)
            identifier = match[1] if match else None
        elif site == 'youtube':
            identifier = (parse_qs(source.query).get('v') or [source.path.rstrip('/').rsplit('/', 1)[-1]])[0]
        else:
            match = re.search(r'/video/(\d+)/?$', source.path)
            identifier = match[1] if match else None
    return site, str(identifier or ('url:' + url))


def selection(url, opts):
    if platform_of(url) != 'bili':
        return {1}
    if opts.get('pages'):
        return set(opts['pages'])
    page = parse_qs(urlsplit(url).query).get('p', [''])[0]
    return {int(page)} if page.isdecimal() and int(page) > 0 else None


class VideoSubmissions:
    def __init__(self, store, verified_files, page_catalog):
        self.store, self.verified_files, self.page_catalog = store, verified_files, page_catalog
        self.lock = threading.Lock()

    def add_many(self, jobs):
        return self.check(jobs, enqueue=True)

    def check(self, jobs, enqueue=False, receipt=None):
        with self.lock:
            by_key = defaultdict(list)
            for row in reversed(self.store.list(-1)):  # Use the first surviving original, even beyond page 1.
                if row['status'] not in ('done', 'partial', 'queued', 'running'):
                    continue
                key = identity(row['url'], row['options'], row.get('bvid'))
                by_key[key].append(row)
                alias = identity(row['url'], {})
                if alias != key:
                    by_key[alias].append(row)

            result = {'ids': [], 'created_ids': [], 'duplicates': [], 'fully_covered': []}
            file_cache = {}
            pending = []
            pending_indices = []
            for index, (url, opts) in enumerate(jobs):
                key = identity(url, opts)
                pages = selection(url, opts)
                excluded = set()
                # Completed files take precedence over queued copies.
                candidates = sorted(by_key.get(key, ()), key=lambda t: t['status'] in ('queued','running'))
                if pages is None and candidates and 'video' in opts.get('items', []):
                    for row in candidates:
                        known = self.page_catalog(row)
                        if known:
                            pages = set(known)
                            break
                remaining = None if pages is None else set(pages)
                hits = []
                for row in candidates:
                    if 'video' not in opts.get('items', []):
                        break
                    active = row['status'] in ('queued', 'running')
                    files = {}
                    if active:
                        if 'video' not in row['options'].get('items', []):
                            continue
                        covered = selection(row['url'], row['options'])
                        skipped = set(row['options'].get('exclude_pages', []))
                        if covered is None and remaining is None and skipped:
                            # This reservation is for every part except `skipped`.
                            # Earlier hits may already account for those exceptions.
                            remainder = skipped - excluded
                            hits.append({'index':index,'id':row['id'],'title':row.get('title') or url,
                                         'status':row['status'],'path':row.get('folder'),'pages':[],
                                         'extra_items':sorted(set(opts['items']) - set(row['options'].get('items', [])))})
                            remaining = remainder
                            if not remainder:break
                            continue
                        if covered is None and remaining is not None:
                            covered = remaining - skipped
                    else:
                        if row['options'].get('items') and 'video' not in row['options']['items']:
                            continue
                        if row['id'] not in file_cache:
                            files = {}
                            for f in self.verified_files(row):
                                if not f.get('size'):
                                    continue
                                parts = PurePosixPath(f['name']).parts
                                match = re.match(r'P(\d+)(?:_|$)', parts[0]) if len(parts)>1 else None
                                files[int(match[1]) if match else 1] = f['path']
                            file_cache[row['id']] = files
                        files = file_cache[row['id']]
                        covered = set(files)
                        # A Bili single-part archive uses media/file at the root;
                        # multi-part archives always use Pxxx_ directories.
                        if remaining is None and set(files)=={1} and row['results'].get('media', {}).get('status')=='ok':
                            remaining = {1}
                        if (remaining is None and row['status']=='done' and selection(row['url'],row['options']) is None
                                and not row['options'].get('exclude_pages')):
                            recorded = {int(k[6:]) for k in row['results'] if re.fullmatch(r'mediaP\d+',k)}
                            if recorded and recorded==set(files):remaining=set(recorded)
                    hit = (covered if remaining is None else remaining if covered is None else remaining & covered)
                    if hit is not None:
                        hit = hit - excluded
                        if not hit:
                            continue
                        excluded.update(hit)
                    path = next((files[p] for p in sorted(hit or ()) if p in files), row.get('folder'))
                    hits.append({'index': index, 'id': row['id'], 'title': row.get('title') or url,
                                 'status': row['status'], 'path': path, 'pages': sorted(hit or ()),
                                 'extra_items': sorted(set(opts['items']) - set(row['options'].get('items', [])))})
                    if hit is None:
                        remaining = set()
                    elif remaining is not None:
                        remaining -= hit
                    if remaining == set():
                        break
                result['duplicates'].extend(hits)
                if remaining == set() and hits:
                    result['fully_covered'].append(index)
                    result['ids'].extend(h['id'] for h in hits)
                    continue
                if enqueue:
                    new_opts = dict(opts)
                    if excluded and remaining is not None:
                        new_opts['pages'] = sorted(remaining)
                    elif excluded:
                        new_opts['exclude_pages'] = sorted(excluded)
                    # Temporary negative IDs let a second item in this batch see
                    # the pending reservation before a single transactional insert.
                    placeholder = -(len(pending)+1)
                    pending.append((url, new_opts))
                    pending_indices.append(index)
                    by_key[key].append({'id':placeholder,'url':url,'options':new_opts,'status':'queued',
                                        'title':(opts.get('preview') or {}).get('title'), 'folder':None})
                    result['ids'].append(placeholder)
            if receipt is not None:
                def record(db, created):
                    related = defaultdict(list)
                    for hit in result['duplicates']:
                        tid = hit['id']
                        related[hit['index']].append(created[-tid-1] if tid<0 else tid)
                    for index, tid in zip(pending_indices, created):
                        related[index].append(tid)
                    receipt(db, related)
                created = self.store.add_many(pending, receipt=record)
            elif pending:
                created = self.store.add_many(pending)
            else:
                created = []
            if created:
                result['created_ids'] = created
                result['ids'] = [created[-i-1] if i<0 else i for i in result['ids']]
                for hit in result['duplicates']:
                    if hit['id']<0:
                        hit['id'] = created[-hit['id']-1]
            result['ids'] = list(dict.fromkeys(result['ids']))
            return result
