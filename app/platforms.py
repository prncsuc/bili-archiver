"""Platform identity and public single-post links; no arbitrary-site extractor dispatch."""
import re
from urllib.parse import urlsplit

NAMES={'bili':'B 站','youtube':'YouTube','twitter':'Twitter / X','tiktok':'TikTok','douyin':'抖音'}
SOCIAL=('twitter','tiktok','douyin')
HOSTS={'twitter':('x.com','www.x.com','twitter.com','www.twitter.com','mobile.twitter.com'),
       'tiktok':('www.tiktok.com','tiktok.com','vm.tiktok.com','vt.tiktok.com'),
       'douyin':('douyin.com','www.douyin.com','v.douyin.com','www.iesdouyin.com','iesdouyin.com')}


def social_link(raw):
    u=urlsplit(raw);host=(u.hostname or '').lower()
    site=next((s for s,hosts in HOSTS.items() if host in hosts),None)
    if not site:return None
    if u.username or u.password or u.port not in (None,80,443):raise ValueError('不支持带账号或特殊端口的链接')
    path=u.path.rstrip('/')
    if site=='twitter':
        match=re.fullmatch(r'/(?:[\w]+|i/web)/status/(\d+)(/video/[1-4])?',path)
        if match:return site,'https://x.com'+path
    elif site=='tiktok':
        if re.fullmatch(r'/@[\w.]+/video/\d+',path):return site,'https://www.tiktok.com'+path
        if host in ('vm.tiktok.com','vt.tiktok.com') and re.fullmatch(r'/[\w-]+',path):return site,'https://'+host+path+'/'
        if re.fullmatch(r'/t/[\w-]+',path):return site,'https://www.tiktok.com'+path+'/'
    elif site=='douyin':
        match=re.fullmatch(r'/(?:share/)?video/(\d+)',path)
        if match:return site,'https://www.douyin.com/video/'+match[1]
        if host=='v.douyin.com' and re.fullmatch(r'/[\w-]+',path):return site,'https://v.douyin.com'+path+'/'
    raise ValueError('请提供单条视频链接；暂不支持主页、直播、合集或图文相册')


def platform_of(text):
    urls=re.findall(r'https?://[^\s<>"\u3000]+',text or '')
    if urls:
        host=(urlsplit(urls[0]).hostname or '').lower()
        for site,hosts in HOSTS.items():
            if host in hosts:return site
        if host in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be','www.youtu.be'):return 'youtube'
    return 'bili'
