"""任务存储：SQLite。"""
import json
import math
import sqlite3
import threading
import time
from .scheduler import platform_of


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript('''
            create table if not exists tasks(
              id integer primary key autoincrement, url text, options text, status text,
              title text, bvid text, folder text, progress text, error text, results text default '{}',
              created real, started real, finished real);
            create table if not exists logs(task integer, ts real, msg text);
            create table if not exists repairs(
              id text primary key, task integer, revision integer, payload text, published_revision integer default 0);
            ''')
            columns={r[1] for r in self.db.execute('pragma table_info(tasks)')}
            for column in ('platform','phase','phase_label','phase_trace'):
                if column not in columns:
                    self.db.execute(f'alter table tasks add column {column} text')
            for column, kind in (('auto_retry_count','integer default 0'),('retry_at','real'),
                                 ('recovery_state','text'),('recovery_id','text'),('hermes_attempts','integer default 0')):
                if column not in columns:
                    self.db.execute(f'alter table tasks add column {column} {kind}')
            for r in self.db.execute("select id,url from tasks where platform is null").fetchall():
                self.db.execute('update tasks set platform=? where id=?',(platform_of(r['url']),r['id']))
            self.db.execute('create index if not exists task_queue on tasks(status,platform,id)')
            self.db.commit()

    def _row(self, r):
        if not r:
            return None
        d = dict(r)
        d['options'] = json.loads(d['options'] or '{}')
        d['results'] = json.loads(d['results'] or '{}')
        return d

    def add(self, url, options):
        with self.lock:
            cur = self.db.execute('insert into tasks(url,options,status,created,platform,phase) values(?,?,?,?,?,?)',
                                  (url, json.dumps(options, ensure_ascii=False), 'queued', time.time(),platform_of(url),'queued'))
            self.db.commit()
            return cur.lastrowid

    def add_many(self, jobs, receipt=None):
        """A confirmed preview batch is all-or-nothing."""
        with self.lock, self.db:
            ids = []
            for url, options in jobs:
                cur = self.db.execute('insert into tasks(url,options,status,title,created,platform,phase) values(?,?,?,?,?,?,?)',
                                      (url, json.dumps(options, ensure_ascii=False), 'queued',
                                       (options.get('preview') or {}).get('title'), time.time(),platform_of(url),'queued'))
                ids.append(cur.lastrowid)
            if receipt is not None:
                receipt(self.db, ids)
            return ids

    def get(self, tid):
        with self.lock:
            return self._row(self.db.execute('select * from tasks where id=?', (tid,)).fetchone())

    def record_phase(self, tid, phase, label):
        with self.lock,self.db:
            row=self.db.execute('select phase_trace from tasks where id=?',(tid,)).fetchone()
            if not row:return
            trace=json.loads(row[0] or '[]')
            if not trace or (trace[-1]['phase'],trace[-1]['label'])!=(phase,label):
                trace.append({'phase':phase,'label':label,'at':time.time()})
            self.db.execute('update tasks set phase=?,phase_label=?,progress=?,phase_trace=? where id=?',
                            (phase,label,label,json.dumps(trace[-18:],ensure_ascii=False),tid))

    def list(self, limit=100):
        with self.lock:
            return [self._row(r) for r in self.db.execute(
                 'select * from tasks order by id desc limit ?', (limit,)).fetchall()]

    def page(self, page=1, size=20, state='all', query='', anchor=None):
        if size not in (20,50,100) or page<1 or state not in ('all','active','done','attention','cancelled'):
            raise ValueError('无效分页参数')
        query=str(query).strip()[:200]
        with self.lock:
            counts=dict(self.db.execute('select status,count(*) from tasks group by status').fetchall())
            latest=self.db.execute('select max(id) from tasks').fetchone()[0] or 0
            anchor=latest if anchor is None else max(0,int(anchor))
            where=['id<=?'];args=[anchor]
            states={'active':('queued','running','cancelling'),'done':('done',),
                    'attention':('partial','failed'),'cancelled':('cancelled',)}.get(state)
            if states:
                where.append('status in ('+','.join('?' for _ in states)+')');args.extend(states)
            if query.startswith('#') and query[1:].isascii() and query[1:].isdigit():
                where.append('id=?');args.append(query[1:])
            elif query:
                where.append("(instr(lower(coalesce(title,'')),lower(?))>0 or instr(lower(url),lower(?))>0 "
                             "or instr(lower(coalesce(bvid,'')),lower(?))>0 or cast(id as text)=?)")
                args.extend([query,query,query,query.lstrip('#')])
            clause=' and '.join(where)
            total=self.db.execute('select count(*) from tasks where '+clause,args).fetchone()[0]
            pages=max(1,(total+size-1)//size);page=min(page,pages)
            rows=self.db.execute('select * from tasks where '+clause+' order by id desc limit ? offset ?',
                                 [*args,size,(page-1)*size]).fetchall()
            new=self.db.execute('select count(*) from tasks where id>?',(anchor,)).fetchone()[0]
            newest=self.db.execute('select id,title,url from tasks order by id desc limit 1').fetchone()
            return {'items':[self._row(r) for r in rows],'page':page,'page_size':size,'total':total,'pages':pages,
                    'anchor':anchor,'new_count':new,'counts':counts,'all_total':sum(counts.values()),
                    'newest':dict(newest) if newest else None}

    def next_task(self, platform=None):
        """原子地取出一个排队任务并标为运行中，避免与取消操作抢状态。"""
        with self.lock:
            r = self.db.execute("select * from tasks where status='queued' and (retry_at is null or retry_at<=?)"+
                                (' and platform=?' if platform else '')+' order by id limit 1',
                                (time.time(),platform) if platform else (time.time(),)).fetchone()
            if not r:
                return None
            retained = r['results'] if json.loads(r['options'] or '{}').get('retry_failed_only') else '{}'
            self.db.execute("update tasks set status='running', started=?, results=?, error=null, "
                            "progress=null, retry_at=null, phase='preparing', phase_label=null, finished=null where id=? and status='queued'", (time.time(), retained, r['id']))
            self.db.commit()
            return self._row(r)

    def cleanup_finished(self, days, execute=False, cutoff=None, anchor=None):
        """Preview or remove old terminal records and logs. Never touches archive files."""
        if type(days) is not int or not 1 <= days <= 36500:
            raise ValueError('天数需要是1到36500之间的整数')
        latest_cutoff = time.time() - days * 86400
        if cutoff is None:
            if execute:
                raise ValueError('请先预览清理范围')
            cutoff = latest_cutoff
        if type(cutoff) not in (int, float) or not math.isfinite(cutoff) or cutoff > latest_cutoff:
            raise ValueError('清理时间范围无效，请重新预览')
        if anchor is not None and (type(anchor) is not int or anchor < 0):
            raise ValueError('清理记录范围无效')
        if execute and anchor is None:
            raise ValueError('请先预览清理范围')
        with self.lock, self.db:
            if anchor is None:
                anchor = self.db.execute('select coalesce(max(id),0) from tasks').fetchone()[0]
            where = "status in ('done','partial','failed','cancelled') and coalesce(finished,created)<? and id<=?"
            args = (cutoff, anchor)
            ids = [r[0] for r in self.db.execute('select id from tasks where ' + where, args).fetchall()]
            if execute:
                self.db.execute('delete from logs where task in (select id from tasks where ' + where + ')', args)
                for tid in ids:
                    self._close_repairs_locked(tid, 'removed')
                self.db.execute('delete from tasks where ' + where, args)
            return {'days': days, 'cutoff': cutoff, 'anchor': anchor, 'count': len(ids), 'files_deleted': False}

    def request_cancel(self, tid):
        """排队中直接取消；运行中标为 cancelling，由 worker 在下一个检查点停止。"""
        with self.lock:
            self.db.execute("update tasks set status=case status when 'queued' then 'cancelled' "
                            "else 'cancelling' end, finished=case status when 'queued' then ? else finished end, "
                            "retry_at=null where id=? and status in ('queued','running')", (time.time(),tid))
            self.db.execute("update tasks set phase=null,phase_label=null,recovery_state=null,finished=coalesce(finished,?) "
                            "where id=? and status='cancelled'",(time.time(),tid))
            state=self.db.execute('select status from tasks where id=?',(tid,)).fetchone()
            if state and state[0]=='cancelled':self._close_repairs_locked(tid,'cancelled')
            self.db.commit()

    def is_cancelling(self, tid):
        with self.lock:
            r = self.db.execute('select status from tasks where id=?', (tid,)).fetchone()
            return not r or r[0] == 'cancelling'

    def finish(self, tid, status, **kw):
        """只在任务仍归 worker 管时写最终状态，防止覆盖重试或删除。"""
        kw['status'] = status
        kw['phase'] = None
        kw['phase_label'] = None
        with self.lock:
            current = self.db.execute('select status from tasks where id=?', (tid,)).fetchone()
            if current and current[0] == 'cancelling':
                kw['status'] = 'cancelled'
            self.db.execute(f"update tasks set {','.join(k + '=?' for k in kw)} "
                            "where id=? and status in ('running','cancelling')", (*kw.values(), tid))
            if current and current[0] in ('running','cancelling') and kw['status'] in ('done','cancelled'):
                self._close_repairs_locked(tid,'resolved' if kw['status']=='done' else 'cancelled')
                self.db.execute('update tasks set recovery_state=?, retry_at=null where id=?',
                                ('resolved' if kw['status']=='done' else None,tid))
            self.db.commit()

    def requeue(self, tid, from_hermes=False, recovery_id=None):
        """只允许已结束的任务重新排队。返回是否成功。"""
        with self.lock:
            row=self.db.execute('select * from tasks where id=?',(tid,)).fetchone()
            if not row or row['status'] not in ('partial','failed','cancelled'):
                return False
            if from_hermes and (row['status']=='cancelled' or (row['hermes_attempts'] or 0)>=1
                                or not row['recovery_id'] or row['recovery_id']!=recovery_id):
                return False
            options=json.loads(row['options'] or '{}')
            options['retry_failed_only']=row['status'] in ('partial','failed')
            if options['retry_failed_only'] and row['folder']:
                options['retry_folder']=row['folder']
            cur = self.db.execute("update tasks set status='queued', phase='queued', phase_label=null, error=null, progress=null, options=?, "
                                  "auto_retry_count=?,retry_at=null,recovery_state=null,recovery_id=?,hermes_attempts=? "
                                  "where id=? and status in ('partial','failed','cancelled')",
                                  (json.dumps(options,ensure_ascii=False),row['auto_retry_count'] if from_hermes else 0,
                                   row['recovery_id'] if from_hermes else None,
                                   1 if from_hermes else 0,tid))
            self._close_repairs_locked(tid,'retrying' if from_hermes else 'superseded')
            self.db.commit()
            return cur.rowcount == 1

    def fail_or_retry(self, tid, errors, policy, clock=None):
        """A single transaction decides retry/escalation; delays own no scheduler slot."""
        from .recovery import build_order
        from .download_errors import safe_error
        import uuid
        now=time.time() if clock is None else clock
        errors=[safe_error(e) for e in errors]
        with self.lock, self.db:
            raw=self.db.execute('select * from tasks where id=?',(tid,)).fetchone()
            if not raw or raw['status'] not in ('running','cancelling'):
                return 'ignored'
            row=self._row(raw)
            if row['status']=='cancelling':
                self.db.execute("update tasks set status='cancelled',phase=null,phase_label=null,retry_at=null,finished=? where id=?",(now,tid))
                self._close_repairs_locked(tid,'cancelled')
                return 'cancelled'
            count=int(row.get('auto_retry_count') or 0)
            delays=policy['delays']
            if policy['retryable'] and count<len(delays) and not row.get('hermes_attempts'):
                when=now+delays[count]
                opts=row['options'];opts['retry_failed_only']=True
                if row.get('folder'):opts['retry_folder']=row['folder']
                self.db.execute("update tasks set status='queued',phase='retry_wait',phase_label=?,progress=null,error=null,"
                                "retry_at=?,auto_retry_count=?,recovery_state='retry_wait',finished=null,options=? where id=?",
                                (f'等待自动重试 {count+1}/{len(delays)}',when,count+1,json.dumps(opts,ensure_ascii=False),tid))
                self.db.execute('insert into logs values(?,?,?)',(tid,now,f'临时错误，{delays[count]} 秒后自动重试（{count+1}/{len(delays)}），等待不占下载名额'))
                return 'retry_wait'
            status='partial' if any(v.get('status')=='ok' for v in row['results'].values()) else 'failed'
            identifier=(row.get('recovery_id') if row.get('hermes_attempts') else None) or 'task-'+str(tid)+'-'+uuid.uuid4().hex[:16]
            payload=build_order(row,errors,policy['category'],count,len(delays),now)
            payload['recent_logs']=[{'ts':r['ts'],'message':safe_error(r['msg'])[:300]}
                                    for r in self.db.execute('select ts,msg from logs where task=? order by rowid desc limit 12',(tid,)).fetchall()][::-1]
            payload['id']=identifier
            self.db.execute('insert into repairs(id,task,revision,payload,published_revision) values(?,?,1,?,0) '
                            'on conflict(id) do update set revision=repairs.revision+1,payload=excluded.payload',
                            (identifier,tid,json.dumps(payload,ensure_ascii=False)))
            self.db.execute("update tasks set status=?,phase=null,phase_label=null,progress=null,retry_at=null,"
                            "error=?,finished=?,recovery_state='pending_hermes',recovery_id=? where id=?",
                            (status,'；'.join(errors)[:800],now,identifier,tid))
            self.db.execute('insert into logs values(?,?,?)',(tid,now,'自动重试未解决，故障工单已保存；按外部排错配置处理'))
            return 'pending_hermes'

    def _close_repairs_locked(self, tid, state):
        for row in self.db.execute('select * from repairs where task=?',(tid,)).fetchall():
            payload=json.loads(row['payload'])
            if payload['state'] not in ('open','retrying') or payload['state']==state:continue
            payload['state']=state;payload['updated_at']=time.time()
            self.db.execute('update repairs set revision=revision+1,payload=? where id=?',
                            (json.dumps(payload,ensure_ascii=False),row['id']))

    def pending_repairs(self):
        with self.lock:
            return [{'id':r['id'],'revision':r['revision'],'payload':json.loads(r['payload'])}
                    for r in self.db.execute('select * from repairs where published_revision<revision').fetchall()]

    def mark_repair_published(self, identifier, revision):
        with self.lock,self.db:
            self.db.execute('update repairs set published_revision=? where id=? and revision=?',
                            (revision,identifier,revision))

    def repair_state(self, identifier):
        with self.lock:
            row=self.db.execute('select payload from repairs where id=?',(identifier,)).fetchone()
            return json.loads(row[0]) if row else None

    def delete_finished(self, tid, cleanup=None):
        with self.lock:
            row = self.db.execute('select * from tasks where id=?', (tid,)).fetchone()
            if not row or row['status'] in ('queued','running','cancelling'):
                return False
            if cleanup:
                # Hold the lock across cleanup so a retry cannot start writing here.
                tasks = [self._row(r) for r in self.db.execute('select * from tasks').fetchall()]
                cleanup(self._row(row), tasks)
            cur = self.db.execute("delete from tasks where id=? and status not in "
                                  "('queued','running','cancelling')", (tid,))
            if cur.rowcount:
                self.db.execute('delete from logs where task=?', (tid,))
                self._close_repairs_locked(tid,'removed')
            self.db.commit()
            return cur.rowcount == 1

    def requeue_running(self):
        with self.lock:
            for row in self.db.execute("select id from tasks where status='cancelling'").fetchall():
                self._close_repairs_locked(row['id'],'cancelled')
            self.db.execute("update tasks set status='queued',phase='queued',phase_label=null,progress=null where status='running'")
            self.db.execute("update tasks set status='cancelled',phase=null,phase_label=null,finished=coalesce(finished,?) "
                            "where status='cancelling'",(time.time(),))
            self.db.commit()

    def queued_counts(self):
        with self.lock:
            return dict(self.db.execute("select platform,count(*) from tasks where status='queued' group by platform").fetchall())

    def update(self, tid, **kw):
        if not kw:
            return
        with self.lock:
            self.db.execute(f"update tasks set {','.join(k + '=?' for k in kw)} where id=?",
                            (*kw.values(), tid))
            self.db.commit()

    def result(self, tid, key, value):
        with self.lock:
            r = json.loads(self.db.execute('select results from tasks where id=?', (tid,)).fetchone()[0] or '{}')
            r[key] = value
            self.db.execute('update tasks set results=? where id=?', (json.dumps(r, ensure_ascii=False), tid))
            self.db.commit()

    def log(self, tid, msg):
        with self.lock:
            self.db.execute('insert into logs values(?,?,?)', (tid, time.time(), msg))
            self.db.commit()

    def logs(self, tid):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                'select ts,msg from logs where task=? order by rowid', (tid,)).fetchall()]

    def delete(self, tid):
        self.delete_finished(tid)
