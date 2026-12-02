"""Single-video Twitter/X, TikTok and Douyin adapters built on yt-dlp.

Cookies are per platform. Public direct requests first; only overseas network
failures acquire Ninja. Multi-video posts must explicitly select a video.
"""
import http.cookiejar
import re
import urllib.request
import json
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from pathlib import Path

from .bili import BiliError
from .youtube import YouTube,LoginRequired,pick_best
from .platforms import NAMES,HOSTS,social_link
from .download_errors import safe_error


def network_limited(error):
    return bool(re.search(r'timed out|timeout|connection|network|reset|SSL|unable to download webpage|geo.restrict|not available in your|HTTP Error 403',str(error),re.I))


class Social(YouTube):
    def __init__(self,site,*args,**kwargs):
        super().__init__(*args,**kwargs);self.site=site;self.label=NAMES[site]
        self.cookie_file=self.data_dir/(site+'-cookies.txt')

    def save_cookies(self,text):
        text=text.replace('\r\n','\n')
        first=text.lstrip().splitlines()[0] if text.strip() else ''
        if not first.startswith(('# Netscape HTTP Cookie File','# HTTP Cookie File')):
            raise BiliError('请上传 Netscape 格式的 cookies.txt')
        domains={'twitter':('x.com','twitter.com'),'tiktok':('tiktok.com',),'douyin':('douyin.com','iesdouyin.com')}[self.site]
        filtered=[first]
        for line in text.splitlines()[1:]:
            if not line or (line.startswith('#') and not line.startswith('#HttpOnly_')):continue
            fields=line.split('\t')
            if len(fields)!=7:raise BiliError('Cookie 文件行格式不正确')
            domain=fields[0].removeprefix('#HttpOnly_').lstrip('.')
            if any(domain==d or domain.endswith('.'+d) for d in domains):filtered.append(line)
        if len(filtered)==1:raise BiliError('文件里没有 '+self.label+' 的 Cookie')
        with self.cookie_lock:
            tmp=self.cookie_file.with_suffix('.tmp');tmp.write_text('\n'.join(filtered)+'\n');tmp.chmod(0o600)
            try:
                jar=http.cookiejar.MozillaCookieJar(str(tmp));jar.load(ignore_discard=True,ignore_expires=True)
                tmp.replace(self.cookie_file)
            finally:tmp.unlink(missing_ok=True)

    def _opts(self,*args,**kwargs):
        options=super()._opts(*args,**kwargs)
        options.pop('extractor_args',None)
        options['playlistend']=5
        options['extractor_retries']=1
        options['socket_timeout']=12
        if not options.get('proxy'):options['proxy']=''
        return options

    def _canonical(self,url,proxy):
        site,canonical=social_link(url)
        if site!=self.site:raise BiliError('平台与链接不匹配')
        # Follow only the platform's public hosts; never let a short link target a LAN URL.
        host=urlsplit(canonical).hostname
        if host not in ('v.douyin.com','vm.tiktok.com','vt.tiktok.com') and '/t/' not in canonical:return canonical
        allowed=HOSTS[self.site]
        class Redirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,req,fp,code,msg,headers,newurl):
                u=urlsplit(newurl)
                if u.scheme not in ('http','https') or u.hostname not in allowed or u.username or u.password or u.port not in (None,80,443):
                    raise BiliError('短链跳转到了不支持的地址')
                return super().redirect_request(req,fp,code,msg,headers,newurl)
        opener=urllib.request.build_opener(Redirect(),urllib.request.ProxyHandler({'http':proxy,'https':proxy} if proxy else {}))
        if proxy.startswith(('socks5://','socks5h://')):
            from .network import SocksOpener
            opener=SocksOpener(proxy,allowed_hosts=allowed)
        with opener.open(urllib.request.Request(canonical,headers={'User-Agent':'Mozilla/5.0'}),timeout=15) as r:
            final=social_link(r.geturl())
        if not final or final[0]!=self.site:raise BiliError('短链未解析到单条视频')
        return final[1]

    def extract(self,url,proxy,log,use_cookies=False):
        canonical=self._canonical(url,proxy)
        try:
            for attempt in range(2):
                try:
                    info=super().extract(canonical,proxy,log,use_cookies)
                    break
                except BiliError as exc:
                    if (attempt or self.site!='twitter' or not proxy or isinstance(exc,LoginRequired) or
                        not re.search(r'UNEXPECTED_EOF_WHILE_READING|Connection reset by peer',str(exc),re.I)):
                        raise
                    log('X 连接提前断开，使用同一代理和 Cookie 再解析一次')
                    time.sleep(1)
        except BiliError as exc:
            message=safe_error(exc)
            if re.search(r'fresh cookies|cookies.*needed|login|sign in|登录|captcha|验证码',str(exc),re.I):
                raise LoginRequired(self.label+' 需要登录或验证，请在账号页更新本平台 Cookie。'+message[:250]) from exc
            raise
        if info.get('_type') in ('playlist','multi_video'):
            entries=list(info.get('entries') or [])
            if len(entries)!=1 or not entries[0]:
                raise BiliError('该链接包含多个视频，请使用单个视频链接（X 可使用 /video/1 等地址）')
            info=entries[0]
        if info.get('is_live') or info.get('live_status')=='is_live':raise BiliError('暂不支持正在直播的内容')
        formats=info.get('formats') or []
        if not formats:raise BiliError('没有可下载的视频格式，可能是图文或受限内容')
        if info.get('_ba_format_warnings'):raise BiliError(self.label+' 部分格式不可用，停止以避免静默降画质')
        for f in formats:
            if not f.get('vcodec') and f.get('height'):f['vcodec']='unknown'
            if f.get('height') and f.get('acodec') is None:f['acodec']='unknown'
        if self.site=='tiktok':self.verify_tiktok_dimensions(info,proxy,log,use_cookies)
        info.update(_ba_site=self.site,webpage_url=canonical)
        return info

    def verify_tiktok_dimensions(self,info,proxy,log,use_cookies):
        """yt-dlp assumes every 540p web format is 576p; some are genuinely 540p.

        Inspect bounded MP4 headers for those ambiguous variants, not a lower
        alternative download. Keep the raw dimensions for diagnosis.
        """
        measured={}
        for f in info.get('formats') or []:
            identifier=f.get('format_id','')
            if '_540p_' not in identifier or min(f.get('width') or 0,f.get('height') or 0)!=576:continue
            key=re.sub(r'-\d+$','',identifier)
            if key not in measured:
                log('核对 TikTok 540p 档位的实际媒体头，最多读取 1 MB')
                alternatives=[x for x in info['formats'] if re.sub(r'-\d+$','',x.get('format_id',''))==key]
                last=None
                for candidate in alternatives[:3]:
                    try:
                        data=self.media_header(info,candidate,proxy,log,use_cookies)
                        break
                    except Exception as exc:last=exc
                else:raise BiliError('TikTok 媒体头核对失败：'+safe_error(last))
                with tempfile.TemporaryDirectory(prefix='format-probe-',dir=self.data_dir) as directory:
                    file=Path(directory)/'header.mp4';file.write_bytes(data)
                    result=subprocess.run(['ffprobe','-v','quiet','-show_entries','stream=codec_type,width,height,avg_frame_rate',
                                           '-of','json',str(file)],capture_output=True,text=True,timeout=12)
                try:video=next(s for s in json.loads(result.stdout)['streams'] if s.get('codec_type')=='video')
                except (ValueError,KeyError,StopIteration):raise BiliError('TikTok 分辨率标注不确定且媒体头无法核实，停止以避免降画质')
                w,h=video.get('width') or 0,video.get('height') or 0
                if not w or not h:raise BiliError('TikTok 媒体头没有有效分辨率')
                measured[key]=(w,h)
            f['_ba_dimensions_raw']=[f['width'],f['height']]
            f['width'],f['height']=measured[key]

    def media_header(self,info,candidate,proxy,log,use_cookies):
        import yt_dlp
        from yt_dlp.networking import Request
        with self.session_cookies(self._opts(proxy,use_cookies,log),use_cookies) as opts,yt_dlp.YoutubeDL(opts) as y:
            # Extractors can attach scoped CDN session cookies even for guest videos.
            for value in (info.get('cookies'),candidate.get('cookies')):
                if value:y._load_cookies(value,autoscope=False)
            request=Request(candidate['url'],headers={**(info.get('http_headers') or {}),
                **(candidate.get('http_headers') or {}),'Range':'bytes=0-1048575'})
            with y.urlopen(request) as response:return response.read(1048576)

    def resolve(self,url,log):
        cookies=self.has_cookies()
        try:return self.extract(url,'',log,cookies),cookies,''
        except LoginRequired:raise
        except Exception as exc:
            if self.site=='douyin' or not self.ninja.configured or not network_limited(exc):raise
        proxy=self.ninja.acquire(self.site)
        try:
            info=self.extract(url,proxy,log,cookies);info['_ba_proxy_lease']=True
            return info,cookies,proxy
        except Exception as exc:
            if network_limited(exc):self.ninja.report_transfer(self.site,failed=True)
            self.ninja.release();raise


def preview(client,url):
    from .preview import public_quality
    info,cookies,proxy=client.resolve(url,lambda _:None)
    try:
        _,_,quality=pick_best(info.get('formats') or [],client.settings.get('dynamic','sdr'),client.settings.get('codec','auto'))
        return {'site':client.site,'id':str(info['id']),'url':info['webpage_url'],'title':info.get('title') or str(info['id']),
                'author':info.get('uploader') or info.get('channel') or '', 'duration':info.get('duration'),
                'published':info.get('upload_date'),'description':(info.get('description') or '')[:2000],
                'thumbnail':info.get('thumbnail') or '', 'quality':public_quality(quality),
                'subtitles':{'state':'available' if info.get('subtitles') else 'unknown','tracks':[]},
                'warnings':['试用接入：当前仅保存视频、音频、封面及简介；字幕、评论和弹幕暂未接入。'],
                'pages':[],'selected_pages':[],'quality_page':None}
    finally:
        if info.get('_ba_proxy_lease'):client.ninja.release()


def social_plan(worker,t,url,opts,want):
    import json
    from .scheduler import Stage
    from .yt_task import _media,_meta,_cover
    from .media_info import write_media_info
    from .version import VERSION
    from .platforms import platform_of
    site=platform_of(url);client=worker.social[site];name=client.label
    try:info,cookies,proxy=yield Stage(site,'解析 '+name+' 视频',lambda:client.resolve(url,t.log))
    except LoginRequired as exc:raise BiliError(str(exc)) from exc
    try:
        vid=str(info['id']);confirmed=opts.get('preview') or {}
        if confirmed.get('id') and str(confirmed['id'])!=vid:raise BiliError('视频与确认的预览不一致，请重新预览')
        if not want&{'video','audio','cover','meta'}:raise BiliError('此平台请选择视频、音频、封面或简介；其他资源暂未接入')
        folder=yield from worker.folder_plan(t,site,{'up':info.get('uploader') or '未知作者',
            'uid':info.get('uploader_id') or '', 'title':info.get('title') or vid,'id':vid,
            'pubdate':info.get('upload_date') or '', 'year':(info.get('upload_date') or '')[:4],'month':(info.get('upload_date') or '')[4:6]})
        t.set(title=info.get('title') or vid,bvid=vid)
        worker.events.clear(site+'-login')
        # This worker belongs to one task; shared pipeline helpers use its adapter.
        worker.youtube=client
        if want&{'video','audio'}:
            def download():
                nonlocal proxy,info
                required=pick_best(info.get('formats') or [],client.settings.get('dynamic','sdr'),
                                   opts.get('codec') or client.settings.get('codec','auto'))[2]
                try:return _media(worker,t,info,folder,proxy,cookies,opts,'video' in want,'audio' in want)
                except Exception as exc:
                    if proxy or site=='douyin' or not client.ninja.configured or not network_limited(exc):raise
                # A metadata page may be reachable while its CDN is blocked.
                proxy=client.ninja.acquire(site);info['_ba_proxy_lease']=True
                t.log('媒体网络请求受限，改用现有代理重新解析同一视频')
                fresh=client.extract(info['webpage_url'],proxy,t.log,cookies)
                if str(fresh['id'])!=vid:raise BiliError('代理解析视频不一致，停止下载')
                available=pick_best(fresh.get('formats') or [],client.settings.get('dynamic','sdr'),
                                    opts.get('codec') or client.settings.get('codec','auto'))[2]
                if ((available['width'],available['height'])!=(required['width'],required['height']) or
                    (available['fps'] or 0)+.1<(required['fps'] or 0)):
                    raise BiliError('代理重新解析未获得原分辨率和帧率，停止以避免降画质')
                fresh['_ba_proxy_lease']=True;info=fresh
                return _media(worker,t,info,folder,proxy,cookies,opts,'video' in want,'audio' in want)
            yield from worker.step_plan(t,'media',site,'下载 '+name+' 音视频',
                download)
        if 'meta' in want:yield from worker.step_plan(t,'meta','local','保存简介',lambda:_meta(info,folder))
        if 'cover' in want:yield from worker.step_plan(t,'cover',site,'下载封面',lambda:_cover(worker,t,info,folder,proxy,cookies))
        for key in ('subtitle','danmaku','comment'):
            if key in want:worker.store.result(t.id,key,{'status':'none','note':name+' 的此项资源暂未接入'})
        results=worker.store.get(t.id)['results'];media=results.get('media') or {}
        summary=yield Stage('local','记录成品信息',lambda:write_media_info(folder,media,'subtitle' in want,results.get('subtitle'),url))
        if summary:worker.store.result(t.id,'media',{**media,'subtitles':summary})
        results=worker.store.get(t.id)['results']
        yield Stage('local','保存清单',lambda:(folder/'manifest.json').write_text(json.dumps(
            {'app_version':VERSION,'site':site,'id':vid,'results':results},ensure_ascii=False,indent=2)))
    finally:
        if info.get('_ba_proxy_lease'):client.ninja.release()
