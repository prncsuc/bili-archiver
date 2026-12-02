"""B 站接口：扫码登录、视频信息、取流（最高画质优先）、字幕、弹幕、评论。只用标准库。"""
import hashlib
import copy
import http.cookiejar
import json
import time
import urllib.parse
import urllib.request
from functools import reduce
from .media_info import frame_rate

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36')
MIXIN = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
         33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
         61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
         36, 20, 34, 44, 52]
QN_NAMES = {127: '8K 超高清', 126: '杜比视界', 125: 'HDR 真彩', 120: '4K 超清',
            116: '1080P 60帧', 112: '1080P 高码率', 80: '1080P 高清', 74: '720P 60帧',
            64: '720P 高清', 32: '480P 清晰', 16: '360P 流畅', 6: '240P 极速'}
CODEC_RANK = {'avc': 3, 'hev': 2, 'av01': 1}  # 同分辨率和帧率下，兼容性优先


def stream_fps(video):
    """Bili's 720P60/1080P60/4K streams can advertise 62.5 for a 60/59.94fps source.

    Keep the raw field in metadata. This is a tier expectation, not a request to
    change the media rate; the worker must still probe source and output.
    """
    raw=frame_rate(video.get('frameRate') or video.get('frame_rate'))
    if video.get('id') in (74,116,120) and raw==62.5:return 60.0
    return raw


def audio_streams(dash):
    audios=list(dash.get('audio') or [])
    audios+=(dash.get('dolby') or {}).get('audio') or []
    if (dash.get('flac') or {}).get('audio'):audios.append(dash['flac']['audio'])
    return audios


class BiliError(Exception):
    pass


class Client:
    def __init__(self, cookie_file):
        self.cookie_file = str(cookie_file)
        self.jar = http.cookiejar.MozillaCookieJar(self.cookie_file)
        try:
            self.jar.load(ignore_discard=True, ignore_expires=True)
        except (FileNotFoundError, http.cookiejar.LoadError):
            pass
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self._wbi = (0, '')

    def fork(self):
        """Each concurrent task gets an isolated HTTP client and login snapshot."""
        other = Client(self.cookie_file)
        other.jar.clear()
        for cookie in self.jar:
            other.jar.set_cookie(copy.copy(cookie))
        return other

    # ---------- 基础请求 ----------
    def headers(self, referer='https://www.bilibili.com/'):
        return {'User-Agent': UA, 'Referer': referer, 'Origin': 'https://www.bilibili.com'}

    def get(self, url, params=None, raw=False, timeout=30, headers=None):
        if params:
            url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={**self.headers(),**(headers or {})})
        with self.opener.open(req, timeout=timeout) as r:
            data = r.read()
        if raw:
            return data
        j = json.loads(data)
        if j.get('code', 0) != 0:
            raise BiliError(f"{j.get('code')}: {j.get('message')}")
        return j.get('data', j.get('result'))

    def save(self):
        import os
        self.jar.save(ignore_discard=True, ignore_expires=True)
        os.chmod(self.cookie_file, 0o600)

    # ---------- 登录 ----------
    def qr_generate(self):
        d = self.get('https://passport.bilibili.com/x/passport-login/web/qrcode/generate')
        return d['url'], d['qrcode_key']

    def qr_poll(self, key):
        """返回 (状态, 说明)。状态：ok / waiting / scanned / expired。"""
        d = self.get('https://passport.bilibili.com/x/passport-login/web/qrcode/poll',
                     {'qrcode_key': key})
        code = d.get('code')
        if code == 0:
            self.save()
            return 'ok', '登录成功'
        return {86101: ('waiting', '等待扫码'), 86090: ('scanned', '已扫码，请在手机上确认'),
                86038: ('expired', '二维码已过期')}.get(code, ('waiting', d.get('message', '')))

    def nav(self):
        try:
            d = self.get('https://api.bilibili.com/x/web-interface/nav')
        except BiliError:
            return {'login': False}
        vip = d.get('vip') or {}
        return {'login': bool(d.get('isLogin')), 'name': d.get('uname'), 'mid': d.get('mid'),
                'vip': vip.get('status') == 1 and vip.get('type', 0) > 0,
                'vip_label': (vip.get('label') or {}).get('text') or ''}

    def logout(self):
        self.jar.clear()
        self.save()

    # ---------- WBI 签名 ----------
    def _wbi_key(self):
        if time.time() - self._wbi[0] < 3600 and self._wbi[1]:
            return self._wbi[1]
        req = urllib.request.Request('https://api.bilibili.com/x/web-interface/nav', headers=self.headers())
        with self.opener.open(req, timeout=30) as r:
            img = json.loads(r.read())['data']['wbi_img']
        raw = ''.join(u.rsplit('/', 1)[1].split('.')[0] for u in (img['img_url'], img['sub_url']))
        key = reduce(lambda s, i: s + raw[i], MIXIN, '')[:32]
        self._wbi = (time.time(), key)
        return key

    def sign(self, params):
        params = dict(params, wts=round(time.time()))
        params = {k: ''.join(c for c in str(v) if c not in "!'()*") for k, v in sorted(params.items())}
        q = urllib.parse.urlencode(params)
        params['w_rid'] = hashlib.md5((q + self._wbi_key()).encode()).hexdigest()
        return params

    # ---------- 视频 ----------
    def resolve(self, text):
        """从链接或分享文案里取出 BV 号和指定分 P。"""
        import re
        m = re.search(r'https?://b23\.tv/[\w]+', text)
        if m:
            req = urllib.request.Request(m.group(0), headers=self.headers())
            with self.opener.open(req, timeout=20) as r:
                text = r.geturl()
        m = re.search(r'(BV[0-9A-Za-z]{10})', text)
        if not m:
            m2 = re.search(r'av(\d+)', text, re.I)
            if not m2:
                raise BiliError('没有找到 BV 号或 av 号')
            info = self.get('https://api.bilibili.com/x/web-interface/view', {'aid': m2.group(1)})
            bvid = info['bvid']
        else:
            bvid = m.group(1)
        p = re.search(r'[?&]p=(\d+)', text)
        return bvid, int(p.group(1)) if p else None

    def view(self, bvid):
        return self.get('https://api.bilibili.com/x/web-interface/wbi/view', self.sign({'bvid': bvid}))

    def playurl(self, bvid, cid, qn=127):
        return self.get('https://api.bilibili.com/x/player/wbi/playurl', self.sign({
            'bvid': bvid, 'cid': cid, 'qn': qn, 'fnval': 4048, 'fnver': 0, 'fourk': 1}))

    def best_streams(self, bvid, cid, codec='auto', dynamic='sdr'):
        """选出最高画质的视频流和最高音质的音频流。返回 (video, audio, 信息)。

        dynamic='sdr' 时，杜比视界/HDR 与普通 4K 同时存在则优先普通 4K（分辨率相同），
        避免在不支持 HDR 的设备上画面发灰。"""
        d = self.playurl(bvid, cid)
        dash = d.get('dash')
        if not dash:
            raise BiliError('该视频没有 DASH 流（可能是试看或特殊视频）')
        videos = list(dash.get('video') or [])
        audios = audio_streams(dash)
        if not videos:
            raise BiliError('没有可用的视频流')
        for quality in sorted(set(d.get('accept_quality') or []), reverse=True):
            if quality > max(v['id'] for v in videos):
                extra = self.playurl(bvid, cid, quality)
                videos.extend((extra.get('dash') or {}).get('video') or [])
                audios.extend(audio_streams(extra.get('dash') or {}))
        ids = {v['id'] for v in videos}
        accept = set(d.get('accept_quality') or []) | ids
        def dimensions(v):
            width,height=v.get('width') or 0,v.get('height') or 0
            return min(width,height),max(width,height)
        max_size=max(dimensions(v) for v in videos)
        cands=[v for v in videos if dimensions(v)==max_size]
        max_fps=max(stream_fps(v) or 0 for v in cands)
        cands=[v for v in cands if (stream_fps(v) or 0)==max_fps]
        normal=[v for v in cands if v['id'] not in (125,126)]
        hdr=[v for v in cands if v['id'] in (125,126)]
        if dynamic=='sdr' and normal:cands=normal
        elif dynamic=='hdr' and hdr:cands=hdr
        top=max(v['id'] for v in cands)
        cands=[v for v in cands if v['id']==top]

        def rank(v):
            c = v.get('codecs', '')
            pref = 9 if codec != 'auto' and c.startswith(codec) else 0
            return (stream_fps(v) or 0,
                    pref, next((r for k, r in CODEC_RANK.items() if c.startswith(k)), 0),
                    v.get('bandwidth', 0))
        video = max(cands, key=rank)
        source_audio_absent=False
        if not audios:
            # An empty audio list can be legitimate. Confirm at the chosen tier;
            # a missing field, missing video or an API error is not proof of silence.
            confirmation=self.playurl(bvid,cid,top).get('dash') or {}
            audios.extend(audio_streams(confirmation))
            source_audio_absent=('audio' in dash and not audio_streams(dash) and
                                 'audio' in confirmation and not audios and
                                 any(s.get('id')==top for s in confirmation.get('video') or []))
        audio = max(audios, key=lambda a: a.get('bandwidth', 0)) if audios else None
        best = max(accept)
        # 视频列出的最高档必须真正拿到流，否则视为权限不足，交给上层拒绝下载
        limited = best not in ids
        info = {'qn': top, 'qn_name': QN_NAMES.get(top, str(top)),
                'max_qn': best, 'max_qn_name': QN_NAMES.get(best, str(best)),
                'width': video.get('width'), 'height': video.get('height'),
                'fps': stream_fps(video), 'source_fps_raw': video.get('frameRate') or video.get('frame_rate'),
                'source_audio_absent':source_audio_absent,
                'codec': video.get('codecs'), 'audio_id': audio and audio.get('id'),
                'limited': limited}
        return video, audio, info

    @staticmethod
    def urls(stream):
        out = [stream.get('baseUrl') or stream.get('base_url')]
        out += stream.get('backupUrl') or stream.get('backup_url') or []
        return [u for u in out if u]

    # ---------- 附属资源 ----------
    def subtitle_tracks(self, bvid, cid):
        """Metadata only, for preview; does not download subtitle files."""
        d = self.get('https://api.bilibili.com/x/player/wbi/v2', self.sign({'bvid': bvid, 'cid': cid}))
        if d.get('need_login_subtitle'):
            return {'state': 'login_required', 'tracks': []}
        tracks = (d.get('subtitle') or {}).get('subtitles') or []
        return {'state': 'available' if tracks else 'none', 'tracks': tracks}

    def subtitles(self, bvid, cid):
        metadata = self.subtitle_tracks(bvid, cid)
        if metadata['state'] == 'login_required':
            raise BiliError('字幕需要登录后获取，不能判定视频没有字幕')
        out = []
        for s in metadata['tracks']:
            url = s.get('subtitle_url') or ''
            if not url:
                continue
            if url.startswith('//'):
                url = 'https:' + url
            elif url.startswith('http://'):
                url = 'https://' + url[7:]
            out.append({'lan': s.get('lan'), 'name': s.get('lan_doc'),
                        'ai': str(s.get('lan', '')).startswith('ai-') or s.get('type') == 1,
                        'body': json.loads(self.get(url, raw=True))})
        return out

    def danmaku_xml(self, cid):
        import zlib
        data = self.get(f'https://comment.bilibili.com/{cid}.xml', raw=True)
        try:
            return zlib.decompress(data, -zlib.MAX_WBITS)
        except zlib.error:
            return data

    def comments(self, aid, limit=500, replies_per=20, log=None):
        """主评论（按热度）及楼中楼。返回列表，楼中楼 parent 指向主评论 rpid。"""
        out, seen, offset, tops, pages = [], set(), '', 0, 0
        while tops < limit and pages < 200:
            pages += 1
            params = {'oid': aid, 'type': 1, 'mode': 3,
                      'pagination_str': json.dumps({'offset': offset}, separators=(',', ':'))}
            d = self.get('https://api.bilibili.com/x/v2/reply/wbi/main', self.sign(params))
            replies = d.get('replies') or []
            if offset == '':
                for top in ((d.get('top_replies') or []) + [(d.get('upper') or {}).get('top') or {}]):
                    if top and top.get('rpid') not in seen:
                        replies.insert(0, top)
            if not replies:
                break
            for r in replies:
                if tops >= limit:
                    break
                if r['rpid'] in seen:
                    continue
                if log:
                    log(f'评论已取 {len(out)} 条')
                seen.add(r['rpid'])
                tops += 1
                out.append(_comment(r, 0))
                subs = (r.get('replies') or [])[:replies_per]
                if replies_per and r.get('rcount', 0) > len(subs) and len(subs) < replies_per:
                    try:
                        subs = self._sub_replies(aid, r['rpid'], replies_per)
                    except (BiliError, OSError, ValueError):
                        pass
                for s in subs:
                    if s['rpid'] not in seen:
                        seen.add(s['rpid'])
                        out.append(_comment(s, r['rpid']))
            cur = (d.get('cursor') or {})
            offset = ((cur.get('pagination_reply') or {}).get('next_offset')) or ''
            if cur.get('is_end') or not offset:
                break
            if log:
                log(f'评论已取 {len(out)} 条')
            time.sleep(0.6)
        return out

    def _sub_replies(self, aid, root, limit):
        out, seen, pn = [], set(), 1
        while len(out) < limit and pn <= 50:
            d = self.get('https://api.bilibili.com/x/v2/reply/reply',
                         {'oid': aid, 'type': 1, 'root': root, 'ps': 20, 'pn': pn})
            rs = [r for r in (d.get('replies') or []) if r.get('rpid') not in seen]
            if not rs:
                break
            seen.update(r['rpid'] for r in rs)
            out += rs
            pn += 1
            time.sleep(0.4)
        return out[:limit]


def _comment(r, parent):
    m = r.get('member') or {}
    return {'rpid': r.get('rpid'), 'parent': parent, 'reply_to': r.get('parent') or 0,
            'mid': m.get('mid'), 'uname': m.get('uname'), 'ctime': r.get('ctime'),
            'like': r.get('like'), 'rcount': r.get('rcount', 0),
            'message': (r.get('content') or {}).get('message', '')}


def ytdlp_probe(bvid, cookie_file=None):
    """B 站自带接口失败时的备用：用 yt-dlp 检查同一个视频能拿到的最高分辨率。

    只用于判断「是不是我们自己的接口实现过时了」，不用它下载（它不支持大会员扫码登录的 Cookie 以外的高画质判断）。
    返回最高高度，失败返回 0。
    """
    try:
        import yt_dlp
        o = {'quiet': True, 'no_warnings': True, 'skip_download': True}
        if cookie_file:
            o['cookiefile'] = str(cookie_file)
        with yt_dlp.YoutubeDL(o) as y:
            i = y.extract_info(f'https://www.bilibili.com/video/{bvid}', download=False)
        return max([f.get('height') or 0 for f in i.get('formats') or [] if f.get('vcodec') not in (None, 'none')] or [0])
    except Exception:  # noqa: BLE001
        return 0
