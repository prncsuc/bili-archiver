"""Durable collection inbox. Discovery never bypasses the normal task pipeline."""
import json
import math
import re
import sqlite3
import threading
import time

from .collections import CollectionError, collection_link
from .download_errors import safe_error
from .settings import ITEMS
from .version import VERSION

MAX_SOURCES = 30
MAX_ENTRIES = 5000
BATCH_SIZE = 50
MODES = ('manual','notify','auto')
INTERVALS = (60,180,360,720,1440)


def source_key(source):
    if source.get('mid'):
        return ':'.join((source['site'],source['kind'],source['mid'],source.get('id','')))
    return ':'.join((source['site'],source['kind'],source['url']))


class Archives:
    def __init__(self,store,enumerate_source,submissions,clock=time.time,idle=lambda: True):
        self.store,self.enumerate_source,self.submissions,self.clock=store,enumerate_source,submissions,clock
        self.idle=idle
        self.commands=threading.RLock()
        self.wake=threading.Event()
        self.current=None
        self._thread=None
        with store.lock:
            store.db.executescript('''
                create table if not exists archive_sources(
                  id integer primary key autoincrement, source_key text unique, source text, title text,
                  mode text, interval integer, items text, initialized integer default 0,
                  requested integer default 1, checked real, next_scan real, error text, limited integer default 0);
                create table if not exists archive_entries(
                  source integer, id text, title text, url text, author text, duration real, selectable integer,
                  reason text, discovered real, inbox integer, auto_ready integer, submitted integer default 0,
                  primary key(source,id));
                create table if not exists archive_jobs(
                  source integer, entry text, task integer, primary key(source,entry,task));
            ''')

    @staticmethod
    def _settings(body):
        if not isinstance(body,dict):raise CollectionError('归档设置格式不正确')
        title=body.get('title','')
        if not isinstance(title,str):raise CollectionError('名称格式不正确')
        title=title.strip()
        mode=body.get('mode','manual');interval=body.get('interval',360)
        items=body.get('items', ['video','subtitle','cover','meta'])
        if not title or len(title)>100:raise CollectionError('名称需要 1–100 个字符')
        if mode not in MODES or type(interval) is not int or interval not in INTERVALS:
            raise CollectionError('请选择有效的订阅方式和检查间隔')
        if not isinstance(items,list) or not items or any(x not in ITEMS for x in items):
            raise CollectionError('请至少选择一种有效的归档内容')
        return title,mode,interval,json.dumps(list(dict.fromkeys(items)))

    def save(self,body,sid=None):
        title,mode,interval,items=self._settings(body)
        with self.commands,self.store.lock,self.store.db as db:
            if sid is None:
                url=body.get('url','')
                if not isinstance(url,str) or len(url)>2000:raise CollectionError('来源链接格式不正确')
                source=collection_link(url)
                if source['kind'] not in ('account','season','series','playlist'):
                    raise CollectionError('长期归档请使用 UP 主、频道、空间合集或播放列表链接；个人收藏请从账号／合集读取')
                if source['site']=='bili':
                    source['url']='https://space.bilibili.com/'+source['mid']+('/lists/'+source['id']+'?type='+source['kind'] if source['kind']!='account' else '')
                key=source_key(source)
                if db.execute('select 1 from archive_sources where source_key=?',(key,)).fetchone():
                    raise CollectionError('这个来源已保存，请打开已有归档')
                if db.execute('select count(*) from archive_sources').fetchone()[0]>=MAX_SOURCES:
                    raise CollectionError('归档来源已达 30 个上限')
                sid=db.execute('insert into archive_sources(source_key,source,title,mode,interval,items) values(?,?,?,?,?,?)',
                               (key,json.dumps(source),title,mode,interval,items)).lastrowid
            else:
                old=self._source(db,sid)
                db.execute('update archive_sources set title=?,mode=?,interval=?,items=?,next_scan=? where id=?',
                           (title,mode,interval,items,self.clock()+interval*60,sid))
                if mode!='auto' or old['mode']!=mode:
                    db.execute('update archive_entries set auto_ready=0 where source=?',(sid,))
        self.wake.set()
        return {'id':sid}

    @staticmethod
    def _source(db,sid):
        row=db.execute('select * from archive_sources where id=?',(sid,)).fetchone()
        if row is None:raise CollectionError('归档来源不存在')
        return row

    def request(self,sid):
        with self.commands,self.store.lock,self.store.db as db:
            self._source(db,sid)
            if self.current!=sid:db.execute('update archive_sources set requested=1 where id=?',(sid,))
        self.wake.set()
        return {'ok':True}

    def delete(self,sid):
        with self.commands,self.store.lock,self.store.db as db:
            for table,key in (('archive_jobs','source'),('archive_entries','source'),('archive_sources','id')):
                db.execute(f'delete from {table} where {key}=?',(sid,))
        return {'ok':True}

    def _public(self,row):
        data=dict(row)
        data.pop('source_key')
        data['source']=json.loads(data['source']);data['items']=json.loads(data['items'])
        data['scanning']=self.current==row['id']
        return data

    def list(self):
        with self.store.lock:
            rows=self.store.db.execute('''select s.*, count(e.id) total, coalesce(sum(e.inbox),0) unread
                from archive_sources s left join archive_entries e on e.source=s.id group by s.id order by s.id desc''').fetchall()
            return [self._public(r) for r in rows]

    def get(self,sid,page=1,view='all'):
        if view not in ('all','new','pending','attention'):raise CollectionError('筛选无效')
        with self.store.lock:
            db=self.store.db
            source=self._public(self._source(db,sid))
            links={}
            for row in db.execute('''select j.entry,j.task,t.status from archive_jobs j
                                      left join tasks t on t.id=j.task where j.source=? order by j.task''',(sid,)):
                links.setdefault(row['entry'],[]).append({'id':row['task'],'status':row['status']})
            entries=[];counts={key:0 for key in ('new','pending','active','done','attention','unavailable')}
            for row in db.execute('select * from archive_entries where source=? order by discovered desc,rowid',(sid,)):
                entry=dict(row);tasks=links.get(entry['id'],[]);states={t['status'] for t in tasks}
                state=('active' if states & {'running','queued','cancelling'} else
                       'attention' if entry['submitted'] and (not states or states!={'done'}) else
                       'done' if entry['submitted'] else 'pending' if entry['selectable'] else 'unavailable')
                counts[state]+=1;counts['new']+=bool(entry['inbox'])
                if view=='all' or view==state or view=='new' and entry['inbox']:
                    entries.append({**entry,'state':state,'tasks':tasks,'record_removed':None in states})
            pages=max(1,(len(entries)+29)//30);page=max(1,min(page,pages))
            retryable=db.execute('''select count(distinct t.id) from archive_jobs j join tasks t on t.id=j.task
                where j.source=? and t.status in ('failed','partial','cancelled')''',(sid,)).fetchone()[0]
            return {'source':source,'counts':counts,'entries':entries[(page-1)*30:page*30],'page':page,'pages':pages,'retryable':retryable}

    def _rows(self,sid,ids=None,automatic=False):
        with self.store.lock:
            db=self.store.db;source=self._source(db,sid)
            if automatic and source['mode']!='auto':return source,[]
            where='select * from archive_entries where source=? and selectable=1 and submitted=0'
            args=[sid]
            if automatic:where+=' and auto_ready=1'
            if ids is not None:
                where+=' and id in ('+','.join('?' for _ in ids)+')';args.extend(ids)
            return source,db.execute(where+' order by discovered,rowid limit ?',(*args,BATCH_SIZE)).fetchall()

    def submit(self,sid,ids=None,automatic=False):
        if ids is not None and (not isinstance(ids,list) or not 1<=len(ids)<=BATCH_SIZE or
                                any(not isinstance(x,str) or len(x)>32 for x in ids)):
            raise CollectionError('每次请选择 1–50 个视频')
        with self.commands:
            source,rows=self._rows(sid,ids,automatic)
            if not rows:return {'count':0,'created':0}
            site=json.loads(source['source'])['site']
            jobs=[(r['url'],{'items':json.loads(source['items']),'allow_lower':False,
                   'preview':{'site':site,'id':r['id'],'title':r['title'],'author':r['author'],
                              'duration':r['duration'],'version':VERSION}}) for r in rows]

            def receipt(db,related):
                for idx,row in enumerate(rows):
                    if not related[idx]:raise CollectionError('任务未能关联，已取消本批入队')
                    db.executemany('insert or ignore into archive_jobs values(?,?,?)',
                                   [(sid,row['id'],tid) for tid in related[idx]])
                    db.execute('update archive_entries set submitted=1,auto_ready=0,inbox=0 where source=? and id=?',
                               (sid,row['id']))

            try:result=self.submissions.check(jobs,enqueue=True,receipt=receipt)
            except sqlite3.Error as exc:
                raise CollectionError('归档入队未保存，请检查存储后重试。此批未新增任务。') from exc
            return {'count':len(rows),'created':len(result['created_ids'])}

    def retry(self,sid):
        with self.commands:
            with self.store.lock:
                self._source(self.store.db,sid)
                ids=[r[0] for r in self.store.db.execute('''select distinct t.id from archive_jobs j join tasks t on t.id=j.task
                    where j.source=? and t.status in ('failed','partial','cancelled') order by t.id limit ?''',(sid,BATCH_SIZE))]
            return {'count':sum(self.store.requeue(tid) for tid in ids)}

    def scan_once(self):
        with self.commands,self.store.lock:
            if self.current is not None:return False
            row=self.store.db.execute('''select * from archive_sources where requested=1
                or (mode!='manual' and coalesce(next_scan,0)<=?) order by requested desc,coalesce(next_scan,0),id limit 1''',
                (self.clock(),)).fetchone()
            if row is None:return False
        # Do not start periodic listing while existing downloads are waiting or running.
        if not row['requested'] and not self.idle():return False
        with self.commands,self.store.lock:
            if self.current is not None:return False
            row=self.store.db.execute('select * from archive_sources where id=?',(row['id'],)).fetchone()
            if not row or not (row['requested'] or row['mode']!='manual' and (row['next_scan'] or 0)<=self.clock()):return False
            sid=self.current=row['id']
        try:
            source=json.loads(row['source']);site=source['site'];found={};limited=False;error=''
            pattern=r'BV[A-Za-z0-9]{10}' if site=='bili' else r'[A-Za-z0-9_-]{11}'
            deadline=time.monotonic()+180
            stream=None
            try:
                stream=iter(self.enumerate_source(source))
                for n,item in enumerate(stream):
                    if n>=MAX_ENTRIES:limited=True;break
                    if time.monotonic()>deadline:
                        error='检查超时，已保留本次找到的条目，未自动入队';break
                    key=item.get('id','')
                    if not isinstance(key,str) or not re.fullmatch(pattern,key):continue
                    url=f'https://www.bilibili.com/video/{key}/' if site=='bili' else f'https://www.youtube.com/watch?v={key}'
                    duration=item.get('duration')
                    if type(duration) not in (float,int) or not 0<=duration<=864000 or not math.isfinite(duration):duration=None
                    found[key]=(str(item.get('title') or key)[:300],url,str(item.get('author') or '')[:160],
                                duration,int(item.get('selectable',True) is not False),
                                str(item.get('unavailable_reason') or '')[:180])
            except Exception as exc:
                error=safe_error(exc) or '来源读取失败'
            finally:
                if hasattr(stream,'close'):stream.close()
            now=self.clock()
            with self.commands,self.store.lock,self.store.db as db:
                latest=db.execute('select * from archive_sources where id=?',(sid,)).fetchone()
                if latest is None:return True
                initialized=bool(latest['initialized'])
                auto=latest['mode']==row['mode']=='auto' and initialized
                # Discoveries from a partial scan stay pending; a complete first scan establishes the baseline.
                known={r[0] for r in db.execute('select id from archive_entries where source=?',(sid,))}
                for key,entry in found.items():
                    if key not in known and len(known)>=MAX_ENTRIES:
                        limited=True;continue
                    known.add(key)
                    db.execute('''insert into archive_entries(source,id,title,url,author,duration,selectable,reason,discovered,inbox,auto_ready)
                          values(?,?,?,?,?,?,?,?,?,?,?) on conflict(source,id) do update set title=excluded.title,
                          author=excluded.author,duration=excluded.duration,selectable=excluded.selectable,reason=excluded.reason,
                          inbox=case when archive_entries.selectable=0 and excluded.selectable=1 and submitted=0 then excluded.inbox else inbox end,
                          auto_ready=case when archive_entries.selectable=0 and excluded.selectable=1 and submitted=0 then excluded.auto_ready else auto_ready end''',
                          (sid,key,*entry,now,int(initialized and latest['mode']!='manual' and bool(entry[4])),int(auto and bool(entry[4]))))
                db.execute('''update archive_sources set requested=0,checked=?,next_scan=?,error=?,limited=?,initialized=? where id=?''',
                           (now,now+latest['interval']*60,error,int(limited),int(initialized or not (error or limited)),sid))
            if auto and not (error or limited):
                try:self.submit(sid,automatic=True)
                except Exception as exc:
                    with self.store.lock,self.store.db as db:
                        db.execute('update archive_sources set error=? where id=?',('自动入队未完成，待下次检查：'+safe_error(exc),sid))
            return True
        finally:
            with self.commands:self.current=None

    def start(self):
        if self._thread is not None:return
        def run():
            while True:
                self.wake.clear()
                try:worked=self.scan_once()
                except Exception:worked=False
                self.wake.wait(3 if worked else 30)
        self._thread=threading.Thread(target=run,name='archive-scan',daemon=True)
        self._thread.start()
