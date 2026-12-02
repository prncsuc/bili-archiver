"""Read-only account/collection enumeration with paged selection and atomic enqueue."""
import copy
import json
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit,parse_qs

from .bili import BiliError
from .download_errors import safe_error
from .version import VERSION


class CollectionError(ValueError):pass


def collection_link(text):
    if re.fullmatch(r'BV[A-Za-z0-9]{10}',str(text).strip()):
        return {'site':'bili','kind':'video_collection','url':str(text).strip()}
    urls=re.findall(r'https?://[^\s<>"\u3000]+',str(text))
    if len(urls)!=1:raise CollectionError('请输入一个 UP 主、频道、合集或播放列表链接')
    u=urlsplit(urls[0].rstrip('。，）)]'));host=(u.hostname or '').lower();q=parse_qs(u.query)
    if u.username or u.password or u.port not in (None,80,443):raise CollectionError('链接包含不支持的账号或端口')
    favorite = (re.fullmatch(r'/\d+/favlist/?',u.path) if host=='space.bilibili.com' else None)
    media_list = (re.fullmatch(r'/(?:medialist/detail/|list/)?ml(\d+)/?',u.path)
                  if host in ('bilibili.com','www.bilibili.com','m.bilibili.com') else None)
    if favorite or media_list:
        fid = media_list[1] if media_list else (q.get('fid') or [''])[0]
        if not re.fullmatch(r'[0-9]{1,20}',fid) or int(fid)==0:
            raise CollectionError('请打开具体的 B 站收藏夹，再复制含 fid 的链接')
        return {'site':'bili','kind':'favorite','id':fid,'url':f'https://www.bilibili.com/list/ml{fid}'}
    if host in ('bilibili.com','www.bilibili.com','m.bilibili.com') and u.path.rstrip('/')=='/watchlater':
        return {'site':'bili','kind':'watch_later','url':'https://www.bilibili.com/watchlater/'}
    if host=='space.bilibili.com':
        mid=re.match(r'^/(\d+)(?:/|$)',u.path)
        if not mid:raise CollectionError('UP 主空间链接缺少 UID')
        modern=re.fullmatch(r'/\d+/lists/(\d+)/?',u.path)
        if modern:
            kind='series' if q.get('type')==['series'] else 'season';identifier=modern[1]
        elif q.get('season_id'):
            kind='season';identifier=q['season_id'][0]
        elif q.get('sid'):
            kind='series' if 'seriesdetail' in u.path or q.get('type')==['series'] else 'season';identifier=q['sid'][0]
        else:
            if u.path.rstrip('/') not in ('/'+mid[1],'/'+mid[1]+'/video','/'+mid[1]+'/upload/video'):
                raise CollectionError('请使用 UP 主主页，或带 season_id / sid 的合集链接')
            kind='account';identifier=mid[1]
        if not identifier.isdigit():raise CollectionError('合集 ID 不正确')
        return {'site':'bili','kind':kind,'id':identifier,'mid':mid[1],'url':u._replace(fragment='').geturl()}
    if host in ('bilibili.com','www.bilibili.com','m.bilibili.com','b23.tv') or re.fullmatch(r'BV\w{10}',str(text).strip()):
        from .preview import source_link
        site,url=source_link(text)
        if site=='bili':return {'site':'bili','kind':'video_collection','url':url}
    if host in ('youtube.com','www.youtube.com','m.youtube.com'):
        playlist=q.get('list',[''])[0]
        if playlist and re.fullmatch(r'[\w-]+',playlist):return {'site':'youtube','kind':'playlist','id':playlist,'url':'https://www.youtube.com/playlist?list='+playlist}
        if re.fullmatch(r'/(?:@[\w.\-]+|channel/[\w-]+|c/[^/]+|user/[^/]+)(?:/(?:videos|shorts|streams))?/?',u.path):
            return {'site':'youtube','kind':'account','url':'https://www.youtube.com'+u.path.rstrip('/')}
    raise CollectionError('支持 B 站 UP 主、合集、收藏夹和稍后再看，以及 YouTube 频道或播放列表')


class Enumerator:
    def __init__(self,client,youtube):self.client,self.youtube=client,youtube

    def __call__(self,source):
        if source['site']=='bili':
            try:yield from self.bili(source)
            except Exception as exc:
                ninja=self.youtube.ninja if self.youtube else None
                if source['kind'] in ('favorite','watch_later') or not ninja or not ninja.configured or not re.search(r'412|429|timed out|timeout|connection|SSL|reset|network',str(exc),re.I):raise
                proxy=ninja.acquire('bili')
                try:yield from self.bili(source,proxy)
                finally:ninja.release()
        else:
            for attempt in range(2):
                try:yield from self.youtube_entries(source);break
                except Exception as exc:
                    if attempt or not re.search(r'timed out|timeout|connection|SSL|reset|network|502|503',str(exc),re.I):raise
                    time.sleep(3)

    def bili(self,source,proxy=''):
        c=self.client.fork();s=dict(source);kind=s['kind'];page=max(1,int(s.get('_resume_page',1)));seen=set()
        if proxy:
            import urllib.request
            from .network import opener as make_opener
            c.opener=make_opener(proxy,c.jar)
        if kind=='account' and not any(cookie.name=='buvid3' for cookie in c.jar):
            # Normal guest initialization used by Bili's web player. Keep it in
            # this forked request jar; never overwrite the saved login cookies.
            import http.cookiejar
            fingerprint=c.get('https://api.bilibili.com/x/frontend/finger/spi')
            for name,field in (('buvid3','b_3'),('buvid4','b_4')):
                if fingerprint.get(field):c.jar.set_cookie(http.cookiejar.Cookie(0,name,fingerprint[field],None,False,
                    '.bilibili.com',True,True,'/',True,False,None,True,None,None,{}))
        if kind=='video_collection':
            bv,_=c.resolve(s['url']);view=c.view(bv);season=view.get('ugc_season')
            if not season:raise CollectionError('这个视频未提供合集，请用普通视频入口选择分 P，或填写 UP 主主页')
            s.update(kind='season',id=str(season['id']),mid=str((view.get('owner') or {})['mid']));kind='season'
        if kind in ('favorite','watch_later'):
            yield from self.bili_saved(c,s,kind,page)
            return
        while True:
            if kind=='account':
                from yt_dlp.extractor.bilibili import BilibiliBaseIE
                params={'mid':s['mid'],'pn':page,'ps':30,'order':'pubdate',**BilibiliBaseIE()._dm_params}
                for attempt in range(2):
                    try:
                        data=c.get('https://api.bilibili.com/x/space/wbi/arc/search',c.sign(params),
                                   headers={'Referer':'https://space.bilibili.com/'+s['mid'],
                                            'Origin':'https://space.bilibili.com'})
                        break
                    except Exception as exc:
                        if attempt or not re.search(r'412|429|timeout|timed out|SSL|connection',str(exc),re.I):raise
                        time.sleep(3)
                entries=(data.get('list') or {}).get('vlist') or [];total=(data.get('page') or {}).get('count')
            elif kind=='season':
                data=c.get('https://api.bilibili.com/x/polymer/web-space/seasons_archives_list',
                           {'mid':s['mid'],'season_id':s['id'],'page_num':page,'page_size':30,'sort_reverse':'false'})
                entries=data.get('archives') or [];total=(data.get('page') or {}).get('total')
            else:
                data=c.get('https://api.bilibili.com/x/series/archives',
                           {'mid':s['mid'],'series_id':s['id'],'pn':page,'ps':30,'sort':'asc','only_normal':'true'})
                entries=data.get('archives') or [];total=(data.get('page') or {}).get('total')
            added=0
            for entry in entries:
                bv=entry.get('bvid')
                if not bv and entry.get('aid'):
                    bv=c.get('https://api.bilibili.com/x/web-interface/view',{'aid':entry['aid']})['bvid']
                if not bv or bv in seen:continue
                seen.add(bv);added+=1
                duration=entry.get('duration')
                if duration is None and isinstance(entry.get('length'),str):
                    try:
                        duration=0
                        for part in entry['length'].split(':'):duration=duration*60+int(part)
                    except ValueError:duration=None
                yield {'site':'bili','id':bv,'title':entry.get('title') or bv,'url':'https://www.bilibili.com/video/'+bv+'/',
                       'author':entry.get('author') or '', 'duration':duration,
                       'thumbnail':entry.get('pic') or '', 'published':entry.get('pubdate') or entry.get('created'),
                        'source_total':total,'source_page':page}
            page_size=30
            if total is not None and ((page-1)*page_size+len(entries)>=int(total)):break
            if not entries:
                if total and (page-1)*page_size<int(total):raise CollectionError('平台提前返回空页，当前列表不完整')
                break
            if not added:raise CollectionError('平台重复返回同一页，已停止读取；当前列表可能不完整')
            page+=1
            if kind=='account':time.sleep(1)

    def bili_saved(self,c,source,kind,page):
        favorite = kind == 'favorite'
        if not favorite and not c.nav().get('login'):
            raise CollectionError('稍后再看需要 B 站登录，请先在账号页扫码')
        size = 20
        seen=set()
        while True:
            try:
                if favorite:
                    data=c.get('https://api.bilibili.com/x/v3/fav/resource/list',
                               {'media_id':source['id'],'pn':page,'ps':size,'order':'mtime','platform':'web'})
                    rows=data.get('medias') or [];total=(data.get('info') or {}).get('media_count')
                    more=data.get('has_more')
                    if more in (0,1):more=bool(more)
                else:
                    data=c.get('https://api.bilibili.com/x/v2/history/toview/web',
                               c.sign({'pn':page,'ps':size,'viewed':0,'key':'','asc':'false','need_split':'true'}))
                    rows=data.get('list') or [];total=data.get('count');more=None
            except BiliError as exc:
                if re.search(r'-101|-400|-403|登录|权限|不公开',str(exc)):
                    raise CollectionError('无法读取此列表：请在账号页确认 B 站已登录，且当前账号有查看权限') from exc
                raise
            added=0
            for row in rows:
                bv=row.get('bvid');aid=row.get('id') or row.get('aid')
                valid=isinstance(bv,str) and bool(re.fullmatch(r'BV[A-Za-z0-9]{10}',bv))
                key=bv if valid else 'unavailable:'+str(aid or f'{page}-{added}')
                if key in seen:continue
                seen.add(key);added+=1
                title=str(row.get('title') or bv or '不可用的收藏条目')
                selectable=valid and not row.get('ogv') and not row.get('bangumi') and title not in ('已失效视频','失效视频','视频已失效')
                yield {'site':'bili','id':key,'title':title,'url':f'https://www.bilibili.com/video/{bv}/' if selectable else '',
                       'author':(row.get('upper') or row.get('owner') or {}).get('name',''), 'duration':row.get('duration'),
                       'published':row.get('pubtime') or row.get('pubdate'),'source_total':total,'source_page':page,
                       'selectable':selectable,'unavailable_reason':'' if selectable else '已失效或不是普通投稿视频'}
            if more is False or (more is None and (total is not None and page*size>=int(total) or total is None and len(rows)<size)):return
            if not added:raise CollectionError('平台返回重复页或空页，列表可能不完整')
            page+=1
            time.sleep(.4)

    def youtube_entries(self,source):
        if not self.youtube:raise CollectionError('YouTube 尚未启用')
        import yt_dlp
        yt=self.youtube;proxy=yt.ninja.acquire();cookies=yt.has_cookies()
        try:
            opts=yt._opts(proxy,cookies,lambda _:None,{'extract_flat':'in_playlist','lazy_playlist':True,
                'noplaylist':False,'ignoreerrors':False,'skip_download':True,'playlistend':10001})
            with yt.session_cookies(opts,cookies) as options,yt_dlp.YoutubeDL(options) as y:
                info=y.extract_info(source['url'],download=False)
                def entries(data,depth=0):
                    if depth>2:raise CollectionError('频道列表层级过多，请使用频道的视频页或播放列表')
                    if data.get('_type') in ('playlist','multi_video'):
                        for row in data.get('entries') or []:
                            if row:yield from entries(row,depth+1)
                        return
                    if data.get('_type') in ('url','url_transparent') and data.get('ie_key')=='YoutubeTab':
                        nested=collection_link(data.get('url',''))
                        if nested['site']!='youtube':raise CollectionError('频道条目跳转到其他平台')
                        yield from entries(y.extract_info(nested['url'],download=False),depth+1)
                        return
                    vid=str(data.get('id') or '')
                    if not re.fullmatch(r'[\w-]{11}',vid):return
                    unavailable=data.get('availability') in ('private','needs_auth') or data.get('title') in ('[Private video]','[Deleted video]')
                    live=data.get('live_status') in ('is_live','is_upcoming')
                    yield {'site':'youtube','id':vid,'url':'https://www.youtube.com/watch?v='+vid,
                           'title':data.get('title') or vid,'author':data.get('channel') or data.get('uploader') or '',
                           'duration':data.get('duration'),'thumbnail':(data.get('thumbnails') or [{}])[-1].get('url',''),
                           'published':data.get('timestamp'),'selectable':not (unavailable or live),
                           'unavailable_reason':'直播或尚未开始' if live else '私有、删除或当前账号不可访问' if unavailable else ''}
                yield from entries(info)
        finally:yt.ninja.release()


class Collections:
    def __init__(self,enumerator,ttl=3600,clock=time.time):
        self.enumerator,self.ttl,self.clock=enumerator,ttl,clock
        self.lock=threading.RLock();self.records={}
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='collection-list')

    def start(self,text):
        source=collection_link(text)
        with self.lock:
            self.records={k:r for k,r in self.records.items() if r['expires_at']>self.clock()}
            if sum(r['state']=='loading' for r in self.records.values())>=2 or len(self.records)>=20:
                raise CollectionError('已有列表正在读取，请稍后重试')
            key=secrets.token_urlsafe(24)
            self.records[key]={'id':key,'source':source,'entries':[],'state':'loading','error':None,
                               'expires_at':self.clock()+self.ttl,'confirmed':None,'generation':0}
            self.pool.submit(self._run,key,0)
        return self.get(key)

    def _run(self,key,generation):
        try:
            with self.lock:
                existing=self.records[key]['entries'];source=dict(self.records[key]['source'])
                seen={(e['site'],e['id']) for e in existing}
                if existing and source['site']=='bili':source['_resume_page']=existing[-1].get('source_page',1)
            iterator=iter(self.enumerator(source))
            try:
                for entry in iterator:
                    with self.lock:
                        r=self.records.get(key)
                        if not r or r['generation']!=generation or r['state']!='loading' or r['expires_at']<self.clock():return
                        identity=(entry['site'],entry['id'])
                        if identity in seen:continue
                        if len(seen)>=10000:raise CollectionError('已读取 10000 条，达到单次上限；当前仅能选择已读取内容')
                        seen.add(identity)
                        r['entries'].append({**entry,'index':len(r['entries'])})
                        r['expires_at']=self.clock()+self.ttl
            finally:
                if hasattr(iterator,'close'):iterator.close()
            with self.lock:
                r=self.records.get(key)
                if r and r['generation']==generation and r['state']=='loading':r['state']='ready'
        except Exception as exc:
            with self.lock:
                r=self.records.get(key)
                if r and r['generation']==generation and r['state']=='loading':r.update(state='partial' if r['entries'] else 'failed',error=safe_error(exc))

    def _record(self,key):
        r=self.records.get(key)
        if not r or r['expires_at']<self.clock():raise CollectionError('列表已过期或服务已重启，请重新读取')
        return r

    def get(self,key,page=1,query=''):
        with self.lock:
            r=self._record(key);r['expires_at']=self.clock()+self.ttl
            entries=[e for e in r['entries'] if str(query).strip().lower() in (e['title']+' '+e['id']).lower()]
            pages=max(1,(len(entries)+49)//50);page=max(1,min(int(page),pages))
            return copy.deepcopy({k:r[k] for k in ('id','source','state','error','expires_at')}|{
                'entries':entries[(page-1)*50:page*50],'total':len(r['entries']),'matched':len(entries),
                'page':page,'pages':pages,'confirmed':bool(r['confirmed']),
                'source_total':next((e.get('source_total') for e in r['entries'] if e.get('source_total') is not None),None),
                'selectable_total':sum(e.get('selectable',True) for e in r['entries'])})

    def resume(self,key):
        with self.lock:
            r=self._record(key)
            if r['state'] not in ('partial','failed') or r['confirmed']:raise CollectionError('此列表当前不能继续读取')
            if len(r['entries'])>=10000:raise CollectionError('已达到单次读取上限')
            if sum(x['state']=='loading' for x in self.records.values())>=2:raise CollectionError('其他列表正在读取，请稍后继续')
            r.update(state='loading',error=None,expires_at=self.clock()+self.ttl)
            r['generation']+=1
            self.pool.submit(self._run,key,r['generation'])

    def cancel(self,key):
        with self.lock:
            r=self._record(key)
            if r['state']=='loading':r['state']='partial';r['error']='已停止读取，列表可能不完整；可以选择已读取的视频'

    def confirm(self,key,selection,options,store):
        with self.lock:
            r=self._record(key)
            if r['state'] not in ('ready','partial'):raise CollectionError('请等待读取结束，或先停止读取后选择已有视频')
            indices=selection.get('indices',[]);excluded=selection.get('excluded',[])
            if not isinstance(indices,list) or not isinstance(excluded,list):raise CollectionError('选择格式不正确')
            if any(type(i)is not int or i<0 or i>=len(r['entries']) for i in indices+excluded):raise CollectionError('选择的视频不在当前列表中')
            available={i for i,e in enumerate(r['entries']) if e.get('selectable',True)}
            through=selection.get('through',len(r['entries']))
            if type(through)is not int or through<0 or through>len(r['entries']):raise CollectionError('全选范围不正确')
            chosen=({i for i in available if i<through}|set(indices))-set(excluded) if selection.get('all') is True else set(indices)
            if not chosen<=available:raise CollectionError('所选视频含当前不可下载的内容')
            if not chosen:raise CollectionError('请至少选择一个视频')
            jobs=[]
            for i in sorted(chosen):
                entry=r['entries'][i];opts=copy.deepcopy(options)
                opts['preview']={'id':entry['id'],'title':entry['title'],'site':entry['site'],
                                 'author':entry.get('author',''),'duration':entry.get('duration'),'version':VERSION}
                jobs.append((entry['url'],opts))
            signature=json.dumps(jobs,sort_keys=True,ensure_ascii=False)
            if r['confirmed']:
                if r['confirmed']['signature']!=signature:raise CollectionError('这份列表已提交；如需改变选择请重新读取')
                return r['confirmed']['ids']
            ids=store.add_many(jobs);r['confirmed']={'signature':signature,'ids':ids}
            return ids
