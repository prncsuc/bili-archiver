"""YouTube 任务流程：视频（最高分辨率和帧率）、音频、字幕、直播聊天、封面、评论、简介和元数据。"""
import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

from .bili import BiliError
from .formats import comments_to_csv, comments_to_html
from .youtube import LoginRequired, fps_of, pick_best, probe, remux_mp4, _fps
from .media_info import write_media_info
from .media_names import video_name
from .version import VERSION
from .download_errors import retryable, explain, safe_error, PartialMediaError
from .scheduler import Stage, LocalWork, run_inline


def _safe(name, limit=80):
    import re
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', '_', str(name)).strip(' .')
    return name[:limit].rstrip(' .') or 'untitled'


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def run_youtube(worker, t, url, opts, want):
    t.staged=True
    return run_inline(youtube_plan(worker,t,url,opts,want))


def youtube_plan(worker, t, url, opts, want):
    yt = worker.youtube
    log = t.log
    try:
        info, used_cookies, proxy = yield Stage('youtube','解析 YouTube 视频',lambda:yt.resolve(url,log))
    except LoginRequired as e:
        worker.events.raise_('youtube-login', 'YouTube 要求登录才能下载（可能是机器人验证、年龄限制或会员视频）。'
                             '请在下载页面上传备用 Google 账号的 cookies.txt。', 'warn')
        raise BiliError('YouTube 要求登录：' + str(e)[:300] +
                        '。请在页面「YouTube 登录」上传备用账号的 cookies.txt 后重试。') from e
    try:
        if used_cookies:
            worker.events.clear('youtube-login', 'YouTube 使用已保存的 Cookie 下载成功解析')
        if info.get('_type') == 'playlist':
            raise BiliError('暂不支持播放列表/频道，请提交单个视频链接')
        vid = info['id']
        confirmed = opts.get('preview') or {}
        if confirmed.get('id') and confirmed['id'] != vid:
            raise BiliError('解析结果与确认的视频不一致，请重新预览')
        channel = info.get('channel') or info.get('uploader') or '未知频道'
        cid = info.get('channel_id') or info.get('uploader_id') or ''
        up = info.get('upload_date') or ''
        folder = yield from worker.folder_plan(t, 'youtube', {
            'up': channel, 'uid': cid, 'title': info.get('title', vid), 'id': vid,
            'pubdate': f'{up[:4]}-{up[4:6]}-{up[6:]}' if len(up) == 8 else '', 'year': up[:4], 'month': up[4:6]})
        t.set(title=info.get('title'), bvid=vid)
        log(f"《{info.get('title')}》{vid}，频道 {channel}；代理：{'Ninja' if proxy else '直连'}；"
            f"{'已用登录 Cookie' if used_cookies else '未登录'}")
        manifest = {'app_version': VERSION, 'site': 'youtube', 'id': vid, 'title': info.get('title'), 'source': info.get('webpage_url'),
                    'used_cookies': used_cookies, 'fetched_at': _now()}

        if 'video' in want or 'audio' in want:
            yield from worker.step_plan(t,'media','youtube','下载 YouTube 音视频',
                lambda:_media(worker,t,info,folder,proxy,used_cookies,opts,'video' in want,'audio' in want))
        if 'meta' in want:
            yield from worker.step_plan(t,'meta','local','保存简介与元数据',lambda:_meta(info,folder))
        if 'cover' in want:
            yield from worker.step_plan(t,'cover','youtube','下载封面',lambda:_cover(worker,t,info,folder,proxy,used_cookies))
        if 'subtitle' in want or 'danmaku' in want:
            yield from worker.step_plan(t,'subtitle','youtube','下载字幕与聊天记录',
                lambda:_subs(worker,t,info,folder,proxy,used_cookies,'subtitle' in want,'danmaku' in want))
        if 'comment' in want:
            yield from worker.step_plan(t,'comment','youtube','获取 YouTube 评论',
                lambda:_comments(worker,t,info,folder,proxy,used_cookies,opts))
        results = worker.store.get(t.id)['results']
        media_result = results.get('media') or {}
        summary = yield Stage('local','生成成品信息',lambda:write_media_info(
            folder,media_result,'subtitle' in want,results.get('subtitle'),url))
        if summary:
            worker.store.result(t.id,'media',{**media_result,'subtitles':summary})
        manifest['results'] = worker.store.get(t.id)['results']
        yield Stage('local','保存归档清单',lambda:(folder/'manifest.json').write_text(
            json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8'))
        log('完成')
    finally:
        yt.ninja.release()


def _meta(info, folder):
    keep = {k: v for k, v in info.items() if k not in ('formats', 'requested_formats', 'thumbnails',
                                                         'automatic_captions', 'subtitles', 'heatmap',
                                                          'http_headers','cookies','requested_downloads','url', 'requested_subtitles', '_format_sort_fields')}
    (folder / 'metadata.json').write_text(json.dumps(keep, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    up = info.get('upload_date') or ''
    pub = f'{up[:4]}-{up[4:6]}-{up[6:]}' if len(up) == 8 else up
    tags = ' '.join('#' + x for x in (info.get('tags') or []))
    head = [f"标题：{info.get('title', '')}",
            f"频道：{info.get('channel') or info.get('uploader', '')}（{info.get('channel_id', '')}）",
            f'发布日期：{pub}', f"链接：{info.get('webpage_url', '')}"]
    if info.get('categories'):
        head.append('分类：' + '、'.join(info['categories']))
    if tags:
        head.append('标签：' + tags)
    if info.get('chapters'):
        head.append('\n章节：')
        for c in info['chapters']:
            s = int(c.get('start_time') or 0)
            head.append(f"{s // 3600:d}:{s % 3600 // 60:02d}:{s % 60:02d} {c.get('title', '')}")
    desc = (info.get('description') or '').strip() or '（无简介）'
    (folder / 'description.txt').write_text('\n'.join(head) + '\n\n简介：\n' + desc + '\n', encoding='utf-8')
    return {'note': '简介已保存' if (info.get('description') or '').strip() else '简介为空'}


def _cover(worker, t, info, folder, proxy, cookies):
    thumbs = [x for x in info.get('thumbnails') or [] if x.get('url')]
    if not thumbs:
        return {'_status': 'none', 'note': '没有封面'}
    best = max(thumbs, key=lambda x: ((x.get('width') or 0) * (x.get('height') or 0), x.get('preference') or -99))
    import urllib.request
    from .network import opener as make_opener
    opener = make_opener(proxy)
    last = None
    for _ in range(5):
        try:
            with opener.open(urllib.request.Request(best['url'], headers={'User-Agent': 'Mozilla/5.0'}), timeout=30) as r:
                data = r.read()
            break
        except OSError as e:
            last = e
    else:
        raise BiliError(f'封面下载失败：{last}')
    ext = '.webp' if data[:4] == b'RIFF' else ('.png' if data[:4] == b'\x89PNG' else '.jpg')
    def save():
        (folder/f'cover{ext}').write_bytes(data)
        return {'note': f"{best.get('width') or '?'}x{best.get('height') or '?'}，{len(data) // 1024} KB"}
    return worker.local(t,save,'保存封面')


def _with_refresh(worker, t, info, fn, proxy, cookies, tries=3):
    """Refresh URLs on the same proxy, retaining required quality. Cookie mode propagates to download."""
    import time
    from .platforms import NAMES
    site=info.get('_ba_site') or 'youtube';label=NAMES.get(site,'YouTube')
    cur = info
    for i in range(tries):
        try:
            return fn(cur, cookies)
        except Exception as e:  # noqa: BLE001
            if not retryable(e):
                raise
            if i == tries - 1:
                if worker.updater:
                    worker.updater.maybe_stale(str(e))
                worker.events.raise_(site+'-access', explain(e), 'warn')
                raise BiliError(explain(e)) from e
            worker.check(t)
            t.log(f'下载访问失败，第 {i+1}/{tries-1} 次重新解析（保持原画质要求）：{safe_error(e)[:100]}')
            for _ in range(4*(i+1)):
                worker.check(t)
                time.sleep(.5)
            if not cookies and worker.youtube.has_cookies():
                cookies = True
                t.log('改用已保存的 '+label+' Cookie 重试，不切换代理节点')
            try:
                cur = worker.youtube.extract(info['webpage_url'], proxy, t.log, use_cookies=cookies)
                cur['_ba_retry_attempt'] = i+1
            except LoginRequired as error:
                worker.events.raise_(site+'-login',label+' 要求登录，请在账号页更新本平台 cookies.txt 后重试。','warn')
                raise error
            except Exception as error:
                if not retryable(error) or i == tries-2:
                    raise BiliError(explain(error)) from error


def _media(worker, t, info, folder, proxy, cookies, opts, want_video, want_audio):
    st = worker.settings
    video, audio, sel = pick_best(info.get('formats') or [], st.get('dynamic', 'sdr'),
                                  opts.get('codec') or st.get('codec', 'auto'))
    t.log(f"画质：{sel['label']} {sel['width']}x{sel['height']} {sel['codec']} {sel['dynamic_range']}")
    warns = info.get('_ba_format_warnings') or []
    if want_video and warns and not opts.get('allow_lower'):
        worker.events.raise_('youtube-login', 'YouTube 部分高画质格式被跳过（缺 PO Token 或被限制），'
                             '可能拿不到最高画质。请上传备用账号 cookies.txt，或启用 PO Token 服务。', 'warn')
        raise BiliError('YouTube 跳过了部分格式，可能不是最高画质，已停止视频下载：' + warns[0][:200] +
                        '。可上传备用账号 cookies.txt 后重试；确认接受当前画质时，勾选「允许低于最高画质」。')
    if warns:
        t.log('已按选择接受可能不是最高的画质')
    if want_video and video.get('acodec') in (None, 'none') and not audio and not info.get('_ba_site'):
        raise BiliError('未获得音轨，停止生成不完整成果')
    out = {k: sel[k] for k in ('width', 'height', 'fps', 'codec', 'dynamic_range')}
    tmp = folder / '.parts'
    tmp.mkdir(exist_ok=True)
    check = lambda: worker.check(t)  # noqa: E731
    progress = lambda m: worker.store.update(t.id, progress=m)  # noqa: E731
    yt = worker.youtube
    # Keep successfully downloaded segments for retry. Per-format subdirectories
    # prevent appending bytes from a different codec after re-extraction.
    try:
        return _media_inner(worker, t, info, folder, proxy, cookies, want_video, want_audio, sel, video, audio,
                            out, tmp, check, progress, yt)
    except Exception as error:
        if out.get('file'):
            raise PartialMediaError(explain(error), out) from error
        raise


def _media_inner(worker, t, info, folder, proxy, cookies, want_video, want_audio, sel, video, audio,
                 out, tmp, check, progress, yt):
    def compatible(inf, original, kind):
        formats = inf.get('formats') or []
        candidates = []
        for f in formats:
            if f.get('has_drm'):
                continue
            if kind == 'video':
                if (f.get('width'), f.get('height')) != (sel['width'], sel['height']):
                    continue
                if _fps(f)+.001 < (sel['fps'] or 0):
                    continue
                if f.get('vcodec') != original.get('vcodec') or f.get('dynamic_range') != original.get('dynamic_range'):
                    continue
            else:
                if f.get('vcodec') not in (None, 'none') or f.get('acodec') != original.get('acodec'):
                    continue
                if f.get('language') != original.get('language'):
                    continue
                if (f.get('abr') or f.get('tbr') or 0)+1 < (original.get('abr') or original.get('tbr') or 0):
                    continue
            candidates.append(f)
        if not candidates:
            raise BiliError('Requested format is not available（未获得同分辨率、帧率与编码的格式）')
        candidates.sort(key=lambda f: f['format_id'] != original['format_id'])
        # A refreshed endpoint may keep rejecting one protocol/client. Try another
        # equivalent stream on later attempts; never lower resolution/FPS/codec.
        attempt = inf.get('_ba_retry_attempt', 0)
        ordered=candidates[min(attempt,len(candidates)-1):]+candidates[:min(attempt,len(candidates)-1)]
        if attempt:
            for candidate in ordered:
                check()
                if yt.probe_stream(candidate,inf.get('http_headers') or {},proxy):
                    t.log(f'同画质资源可访问：格式 {candidate["format_id"]}（{candidate.get("protocol", "未知协议")}）')
                    return candidate
            raise BiliError('HTTP 403 或代理连接异常：同画质资源暂时均不可访问')
        return ordered[0]

    def fetch_stream(inf, use_cookies, original, kind):
        if getattr(t,'staged',False) is True:
            worker.store.record_phase(t.id,'downloading','下载视频流' if kind=='video' else '下载音频流')
        f = compatible(inf, original, kind)
        stream_dir = tmp / (kind+'-'+_safe(f['format_id']))
        stream_dir.mkdir(exist_ok=True)
        yt.download(inf, f['format_id'], str(stream_dir/'stream.%(ext)s'), proxy, use_cookies,
                    t.log, progress, check, {'fixup': 'never'})
        made = next((p for p in stream_dir.glob('stream.*') if p.suffix in ('.mkv','.mp4','.webm','.m4a','.opus') and p.is_file()), None)
        if not made:
            raise BiliError('下载没有产出有效音视频文件')
        return made

    vf = af = None
    if want_video or (want_audio and not audio and (video.get('acodec') not in (None,'none') or info.get('_ba_site'))):
        vf = _with_refresh(worker,t,info,lambda inf,c:fetch_stream(inf,c,video,'video'),proxy,cookies)
    if audio and (want_audio or want_video):
        af = _with_refresh(worker,t,info,lambda inf,c:fetch_stream(inf,c,audio,'audio'),proxy,cookies)
    if want_audio and not af and vf:
        # A combined source already has audio; remuxing below extracts it.
        af = vf
    def local_processing():
        try:
            return _finish_media(worker,t,info,folder,want_video,want_audio,sel,out,tmp,vf,af)
        except Exception as error:
            if out.get('file'):
                raise PartialMediaError(explain(error),out) from error
            raise
    return worker.local(t,local_processing,'合并音视频与检查成品')


def _finish_media(worker,t,info,folder,want_video,want_audio,sel,out,tmp,vf,af):
    worker.check(t)
    social=bool(info.get('_ba_site'))
    if social and af==vf and not any(s.get('codec_type')=='audio' for s in probe(vf)):af=None
    for path,kind in ((vf,'video'),(af,'audio')):
        if path and not any(s.get('codec_type')==kind for s in probe(path)):
            raise BiliError('下载文件无法识别为所选音视频流')
    if want_video:
        from .media_repair import normalize_hls
        original_vf=vf
        vf=normalize_hls(vf,tmp,t.log,lambda:worker.check(t))
        if af==original_vf:af=vf
        has_audio=bool(af) or any(s.get('codec_type')=='audio' for s in probe(vf))
        target_mkv = tmp/'assembled.mkv'
        cmd=['ffmpeg','-y','-loglevel','error','-fflags','+genpts','-i',str(vf)]
        if af:cmd+=['-fflags','+genpts','-i',str(af)]
        cmd+=['-map','0:v:0']
        if has_audio:cmd+=['-map','1:a:0' if af else '0:a:0']
        elif not social:raise BiliError('输出文件缺少音轨')
        cmd+=['-c','copy',str(target_mkv)]
        process=subprocess.run(cmd,capture_output=True,text=True)
        if process.returncode:
            t.log('FFmpeg 合并日志：'+safe_error(process.stderr)[-500:])
            target_mkv.unlink(missing_ok=True)
            raise BiliError('Postprocessing: Conversion failed!')
        streams = probe(target_mkv)
        v = next((s for s in streams if s.get('codec_type') == 'video'), {})
        if (v.get('width'), v.get('height')) != (sel['width'], sel['height']):
            raise BiliError(f"分辨率校验失败：应为 {sel['width']}x{sel['height']}，实际 {v.get('width')}x{v.get('height')}")
        if sel['fps'] and abs(fps_of(v) - sel['fps']) > 1.5:
            raise BiliError(f"帧率校验失败：应为 {sel['fps']}，实际 {fps_of(v):.2f}")
        if has_audio and not any(s.get('codec_type') == 'audio' for s in streams):
            raise BiliError('输出文件缺少音轨')
        out.update(fps=round(fps_of(v), 3), codec=v.get('codec_name'), duration=info.get('duration'),
                   audio_codec=next((s.get('codec_name') for s in streams if s.get('codec_type') == 'audio'),None),
                   has_audio=has_audio, source_audio_absent=not has_audio,
                   embedded_subtitles=sum(s.get('codec_type') == 'subtitle' for s in streams))
        mp4 = tmp / 'video.mp4'
        if remux_mp4(target_mkv, mp4):
            final = folder / video_name(info.get('title'), info['id'], '.mp4')
            staged_final=mp4
        else:
            final = folder / video_name(info.get('title'), info['id'], '.mkv')
            staged_final=target_mkv
        final_streams=probe(staged_final)
        final_video=next((s for s in final_streams if s.get('codec_type')=='video'),{})
        if ((final_video.get('width'),final_video.get('height'))!=(sel['width'],sel['height']) or
            abs(fps_of(final_video)-fps_of(v))>.1 or (has_audio and not any(s.get('codec_type')=='audio' for s in final_streams))):
            raise BiliError('最终封装成品校验失败，原始分片已保留')
        staged_final.replace(final)
        out['file'] = final.name
    if want_audio and not af and social:
        out.update(audio_status='none',audio_note='源视频无音轨')
        if not want_video:out.update(_status='none',source_audio_absent=True,has_audio=False)
    elif want_audio:
        if not af:
            raise BiliError('没有单独的音频流')
        final_a = folder / ('audio' + (af.suffix if af != vf else '.mka'))
        staged_a = tmp / ('audio-output'+final_a.suffix)
        if af == vf:
            p=subprocess.run(['ffmpeg','-y','-v','error','-i',str(af),'-vn','-c:a','copy',str(staged_a)],capture_output=True)
            if p.returncode:raise BiliError('音频提取失败')
        else:shutil.copy2(af,staged_a)
        staged_a.replace(final_a)
        out['audio'] = final_a.name
    worker.events.clear((info.get('_ba_site') or 'youtube')+'-access')
    shutil.rmtree(tmp, ignore_errors=True)
    out['note'] = f"{sel['label']} {sel['width']}x{sel['height']} {sel['codec']}"
    return out


def _subs(worker, t, info, folder, proxy, cookies, want_subs, want_chat):
    """人工字幕优先；没有人工字幕时取原语言自动字幕。直播聊天记录作为“弹幕”保存。"""
    manual = info.get('subtitles') or {}
    auto = info.get('automatic_captions') or {}
    chat = 'live_chat' in manual
    langs = [k for k in manual if k != 'live_chat'] if want_subs else []
    picked_auto = []
    if want_subs and not langs and auto:
        # Some extractors expose translated tracks with an -orig suffix too.
        # Prefer the reported source language; don't pick alphabetically-first Arabic/Bengali.
        language = info.get('language') or ''
        candidates = [language+'-orig', language] if language else []
        candidates += ['zh-Hans-orig','zh-Hans','zh-Hant','en-orig','en']
        picked_auto = [next((k for k in candidates if k in auto), '')]
        picked_auto = [k for k in picked_auto if k]
    req = langs + picked_auto + (['live_chat'] if want_chat and chat else [])
    if not req:
        msg = []
        if want_subs:
            msg.append('没有字幕')
        if want_chat:
            msg.append('没有直播聊天记录（YouTube 普通视频没有弹幕）')
        return {'_status': 'none', 'note': '，'.join(msg)}
    d = folder / 'subtitles'
    d.mkdir(exist_ok=True)
    stage = d/'.fetch'
    shutil.rmtree(stage,ignore_errors=True)
    stage.mkdir()
    worker.youtube.download(info, 'bestvideo/best', str(stage / 'sub.%(ext)s'), proxy, cookies, t.log,
                            lambda m: None, lambda: worker.check(t), {
                                'skip_download': True, 'writesubtitles': True,
                                'writeautomaticsub': bool(picked_auto), 'subtitleslangs': req,
                                'subtitlesformat': 'vtt/srt/best', 'postprocessors': [],
                                'ignoreerrors': True})
    return worker.local(t,lambda:_save_subs(worker,t,folder,d,stage,langs,picked_auto,req),
                        '转换字幕与整理聊天记录')


def _save_subs(worker,t,folder,d,stage,langs,picked_auto,req):
    for path in stage.glob('*.vtt'):
        worker.check(t)
        result=subprocess.run(['ffmpeg','-y','-v','error','-i',str(path),str(path.with_suffix('.srt'))],
                              capture_output=True,text=True)
        if result.returncode:
            path.with_suffix('.srt').unlink(missing_ok=True)  # keep VTT as a truthful fallback
    # Only current requested languages count, not leftovers from a previous attempt.
    tracks = []
    for lang in langs + picked_auto:
        saved = next((p for ext in ('srt', 'vtt') if (p := stage / f'sub.{lang}.{ext}').is_file()), None)
        if saved:
            final = d/saved.name
            saved.replace(final)
            tracks.append({'language': lang, 'kind': 'auto' if lang in picked_auto else 'manual',
                           'file': str(final.relative_to(folder))})
    for p in d.glob('*.srt'):
        lines = [x for x in p.read_text(encoding='utf-8', errors='replace').splitlines()
                 if x and not x.isdigit() and '-->' not in x]
        seen, txt = set(), []
        for x in lines:
            if x not in seen:
                txt.append(x)
                seen.add(x)
        p.with_suffix('.txt').write_text('\n'.join(txt) + '\n', encoding='utf-8')
    missing = [lang for lang in langs + picked_auto if lang not in [x['language'] for x in tracks]]
    chat_files=[p for p in stage.glob('sub.live_chat.*') if p.is_file() and not p.name.endswith('.part')]
    chat_saved = bool(chat_files)
    for p in chat_files:p.replace(d/p.name)
    shutil.rmtree(stage,ignore_errors=True)
    if missing or ('live_chat' in req and not chat_saved):
        return {'_status': 'failed', 'note': '部分字幕或聊天记录下载失败：'+', '.join(missing), 'tracks': tracks}
    kinds = []
    if langs:
        kinds.append('人工字幕 ' + '、'.join(langs))
    if picked_auto:
        kinds.append('自动字幕 ' + '、'.join(picked_auto))
    if 'live_chat' in req:
        kinds.append('直播聊天记录')
    return {'note': '；'.join(kinds), 'tracks': tracks, 'chat_saved': chat_saved}


def _comments(worker, t, info, folder, proxy, cookies, opts):
    limit = int(opts.get('comment_limit') or worker.settings.get('comment_limit', 500))
    per = int(opts.get('reply_limit') or worker.settings.get('reply_limit', 20))
    extra = {'getcomments': True, 'skip_download': True, 'extractor_args': {
        'youtube': {'max_comments': [str(limit), str(limit), str(per), str(per)], 'comment_sort': ['top']}}}
    pot = worker.settings.get('pot_url')
    if pot:
        extra['extractor_args']['youtubepot-bgutilhttp'] = {'base_url': [pot]}
    import yt_dlp
    o = worker.youtube._opts(proxy, cookies, t.log, extra)
    with worker.youtube.session_cookies(o,cookies) as options, yt_dlp.YoutubeDL(options) as y:
        full = y.extract_info(info['webpage_url'], download=False)
    raw = full.get('comments') or []
    return worker.local(t,lambda:_save_comments(raw,info,folder,limit,per),'整理评论 JSON / CSV / HTML')


def _save_comments(raw,info,folder,limit,per):
    cs = [{'rpid': c.get('id'), 'parent': 0 if c.get('parent') in (None, 'root') else c.get('parent'),
           'reply_to': 0, 'mid': c.get('author_id'), 'uname': c.get('author'), 'ctime': c.get('timestamp'),
           'like': c.get('like_count') or 0, 'rcount': 0, 'message': c.get('text', '')} for c in raw]
    counts = {}
    for c in cs:
        if c['parent']:
            counts[c['parent']] = counts.get(c['parent'], 0) + 1
    for c in cs:
        c['rcount'] = counts.get(c['rpid'], 0)
    d = folder / 'comments'
    d.mkdir(exist_ok=True)
    (d / 'comments.json').write_text(json.dumps({'fetched_at': _now(), 'limit': limit, 'reply_limit': per,
                                                 'total_reported': info.get('comment_count'), 'comments': cs},
                                                ensure_ascii=False, indent=1), encoding='utf-8')
    (d / 'comments.csv').write_text(comments_to_csv(cs), encoding='utf-8-sig')
    (d / 'comments.html').write_text(comments_to_html(cs, info.get('title', '')), encoding='utf-8')
    tops = sum(1 for c in cs if not c['parent'])
    if not cs:
        return {'_status': 'none', 'note': '没有评论或评论已关闭'}
    return {'note': f"主评论 {tops} 条，回复 {len(cs) - tops} 条（视频共 {info.get('comment_count')}）"}


_ = Path
