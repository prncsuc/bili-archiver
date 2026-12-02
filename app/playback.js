'use strict';

// One player outside the polled task list: task updates never replace its DOM.
const player = {generation:0, session:null, hls:null, timer:null, files:[], task:null,
  opening:false, mode:'preview', pendingPlay:false, originalPrompt:false,
  revision:0, seekTimer:null, seeking:false, stoppedForPause:false, backend:'', stats:null};
const previewVideo = $('previewVideo');

function resetPlaybackStats(){
  player.stoppedForPause=false;player.backend='';player.stats={start:performance.now(),first:null,count:0,ms:0,wait:null,seek:false};
  $('playbackStats').textContent='';
}
function endWait(){const s=player.stats;if(s&&s.wait!==null){s.ms+=performance.now()-s.wait;s.wait=null;}}
function renderPlaybackStats(){
  const s=player.stats;if(!s||!$('playbackDialog').open)return;
  let ahead=0;for(let n=0;n<previewVideo.buffered.length;n++)if(previewVideo.buffered.start(n)<=previewVideo.currentTime&&previewVideo.currentTime<=previewVideo.buffered.end(n)){ahead=previewVideo.buffered.end(n)-previewVideo.currentTime;break;}
  const f=previewVideo.getVideoPlaybackQuality?.(), elapsed=s.ms+(s.wait===null?0:performance.now()-s.wait);
  const path=player.mode==='prepared'?'省流副本直读':player.mode==='original'?'原片直读':player.backend==='vaapi'?'核显解码/缩放/编码':player.backend==='hybrid'?'核显解码/缩放 · CPU编码':'软件转码';
  $('playbackStats').textContent=`${path} · 缓冲 ${ahead.toFixed(1)} 秒 · 起播 ${s.first===null?'等待中':(s.first/1000).toFixed(1)+' 秒'} · 卡顿 ${s.count} 次 / ${(elapsed/1000).toFixed(1)} 秒`+(f?` · 丢帧 ${f.droppedVideoFrames}/${f.totalVideoFrames}`:'');
}

function playbackMessage(text, bad=false) {
  $('playbackStatus').textContent=text;
  $('playbackStatus').classList.toggle('error',bad);
}
function releasePlayback() {
  clearInterval(player.timer);player.timer=null;
  clearTimeout(player.seekTimer);player.seekTimer=null;player.seeking=false;
  const id=player.session;player.session=null;
  if(player.hls){player.hls.destroy();player.hls=null;}
  previewVideo.pause();previewVideo.removeAttribute('src');previewVideo.load();
  if(id)fetch(`/api/playback/${id}/stop`,{method:'POST',credentials:'same-origin',keepalive:true}).catch(()=>{});
}
async function heartbeat(active=!previewVideo.paused) {
  const id=player.session,revision=player.revision;if(!id)return false;
  try{const r=await api(`/api/playback/${id}/heartbeat`,{active,revision});if(player.session!==id||player.revision!==revision)return false;player.backend=r.backend||player.backend;return true;}
  catch(e){if(player.session===id&&player.revision===revision&&!player.seeking)playbackMessage(e.message,true);return false;}
}

function seekPreview() {
  endWait();if(player.stats)player.stats.seek=true;
  playbackMessage('正在跳转到所选位置…');
  if(player.mode!=='preview'||!player.session)return;
  const id=player.session,generation=player.generation,revision=++player.revision;
  const position=previewVideo.currentTime;
  player.seeking=true;player.hls?.stopLoad();clearTimeout(player.seekTimer);
  // Rapid drag events collapse into the latest cursor, rather than queuing old
  // transcodes. Revision checks also reject out-of-order requests/heartbeats.
  player.seekTimer=setTimeout(async()=>{
    try{
      await api(`/api/playback/${id}/seek`,{position,revision});
      if(id!==player.session||generation!==player.generation||revision!==player.revision)return;
      player.seeking=false;
      player.hls?.startLoad(position);
    }catch(e){
      if(id!==player.session||generation!==player.generation||revision!==player.revision)return;
      player.seeking=false;playbackMessage(e.message,true);$('playbackRetry').hidden=false;
    }
  },120);
}
function setPreviewVolume(value) {
  value=Math.max(0,Math.min(100,Number(value)||0));
  // Some iOS browsers leave system volume read-only. Muting still reliably starts silent.
  previewVideo.muted=value===0;
  try{previewVideo.volume=value/100;}catch{}
  $('playbackVolume').value=value;$('playbackVolumeValue').textContent=`${value}%`;
}
async function playPreview() {
  try{await previewVideo.play();}
  catch(e){if(e.name!=='AbortError'){
    player.pendingPlay=false;player.hls?.stopLoad();player.stoppedForPause=!!player.hls;heartbeat(false);
    playbackMessage('已准备好，点画面上的播放按钮开始预览');
  }}
}
async function startPlayback(original=false) {
  const file=player.files[Number($('playbackPart').value)];if(!file)return;
  const generation=++player.generation;
  releasePlayback();player.mode=original?'original':'preview';
  resetPlaybackStats();
  player.opening=true;player.pendingPlay=true;
  $('playbackOriginal').hidden=original;$('playbackEconomy').hidden=!original;
  $('playbackRetry').hidden=true;
  $('playbackMode').textContent=original?'原画质 · 流量取决于原片码率':'省流预览 · 480P · 最高30帧';
  playbackMessage(original?'正在读取原片…':'正在准备省流预览，首次生成可能需要几秒…');
  setPreviewVolume(model.settings?.preview_volume??0);
  try{
    if(original){
      previewVideo.src='/files?p='+encodeURIComponent(file.path);
      player.opening=false;await playPreview();return;
    }
    const result=await api(`/api/tasks/${player.task}/playback`,{path:file.path});
    if(generation!==player.generation||!$('playbackDialog').open){
      if(result.id)fetch(`/api/playback/${result.id}/stop`,{method:'POST',credentials:'same-origin',keepalive:true}).catch(()=>{});return;
    }
    if(result.mode==='prepared'){
      setPreviewVolume(result.volume);player.mode='prepared';player.backend='prepared';player.opening=false;
      $('playbackMode').textContent='省流预览 · 已准备 · 最高480P';previewVideo.src=result.url;await playPreview();return;
    }
    player.session=result.id;player.backend=result.backend||'cpu';player.revision=result.revision||0;setPreviewVolume(result.volume);
    $('playbackMode').textContent=result.profile+' · '+result.bandwidth;
    if(result.hdr)$('playbackMode').textContent+=' · HDR转SDR预览';
    player.timer=setInterval(()=>{if(!player.seeking)heartbeat(player.pendingPlay||!previewVideo.paused);},15000);
    if(window.Hls?.isSupported()){
      const hls=new Hls({enableWorker:false,autoStartLoad:true,maxBufferLength:16,maxMaxBufferLength:20,
        maxBufferSize:2*1024*1024,backBufferLength:8,startFragPrefetch:false,
        // The server owns fragment retries, with a 90-second request deadline.
        // Use the hls.js 1.7 policy; the default first-byte timer is only 10s.
        fragLoadPolicy:{default:{maxTimeToFirstByteMs:95000,maxLoadTimeMs:100000,
          timeoutRetry:null,errorRetry:null}},manifestLoadingMaxRetry:1,
        xhrSetup:(xhr,url)=>{
          const endpoint=new URL(url,location.href);
          if(endpoint.origin===location.origin&&/\/api\/playback\/[a-f0-9]{32}\/\d+\.ts$/.test(endpoint.pathname)){
            endpoint.searchParams.set('r',String(player.revision));xhr.open('GET',endpoint.href,true);
          }
        }});
      player.hls=hls;
      hls.on(Hls.Events.MANIFEST_PARSED,()=>{if(generation===player.generation)playPreview();});
      hls.on(Hls.Events.FRAG_BUFFERED,()=>{
        if(generation===player.generation&&!player.seeking&&!player.pendingPlay&&previewVideo.paused){
          hls.stopLoad();player.stoppedForPause=true;heartbeat(false);playbackMessage('已暂停 · 当前位置已准备');
        }
      });
      hls.on(Hls.Events.ERROR,(_event,data)=>{
        if(generation!==player.generation||!data.fatal)return;
        if(player.seeking||(data.response?.code===409&&previewVideo.paused))return;
        player.pendingPlay=false;heartbeat(false);hls.stopLoad();
        let serverError='';try{serverError=JSON.parse(data.response?.text||'{}').error||'';}catch{}
        playbackMessage(serverError||(data.response?.code===410?'预览已过期或原片变化，请重试':
          '预览暂时无法播放。NAS可能正忙，或此视频转码失败；请重试。'),true);
        $('playbackRetry').hidden=false;
      });
      hls.loadSource(result.url);hls.attachMedia(previewVideo);
    }else if(previewVideo.canPlayType('application/vnd.apple.mpegurl')){
      previewVideo.src=result.url;await playPreview();
    }else{throw Error('当前浏览器不支持此预览方式，请换用较新的浏览器');}
    player.opening=false;
  }catch(e){
    if(generation!==player.generation)return;
    player.opening=false;player.pendingPlay=false;heartbeat(false);
    playbackMessage(e.message,true);$('playbackRetry').hidden=false;
  }
}
async function openPlayback(id, jump=null) {
  const generation=++player.generation;
  releasePlayback();player.task=id;player.files=[];
  $('playbackTitle').textContent=model.tasks.find(t=>t.id===id)?.title||'视频预览';
  $('playbackPart').replaceChildren();$('playbackPartRow').hidden=true;
  $('playbackDownload').removeAttribute('href');
  $('playbackOriginal').hidden=true;$('playbackEconomy').hidden=true;$('playbackRetry').hidden=true;
  $('playbackMode').textContent='省流预览';
  playbackMessage('正在读取成品视频…');openDialog('playbackDialog');
  try{
    const result=await api(`/api/tasks/${id}/videos`);
    if(generation!==player.generation||!$('playbackDialog').open)return;
    player.files=result.files||[];
    if(!player.files.length)throw Error('没有找到可预览的成品视频，文件可能已移动或删除');
    const part=jump?player.files.findIndex(file=>file.path===jump.path):0;
    if(part<0)throw Error('对应的成品已移动或无法预览');
    player.files.forEach((f,i)=>{const option=document.createElement('option');option.value=i;option.textContent=f.name;$('playbackPart').append(option);});
    $('playbackPartRow').hidden=player.files.length<2;
    $('playbackPart').value=part;
    $('playbackDownload').href=fileDownloadUrl(player.files[part]);
    if(jump&&Number.isFinite(jump.start)&&jump.start>0){
      const openingGeneration=player.generation+1;
      const onMetadata=()=>{
        if(player.generation!==openingGeneration||!$('playbackDialog').open)return;
        const end=Number.isFinite(previewVideo.duration)?Math.max(0,previewVideo.duration-.1):jump.start;
        previewVideo.currentTime=Math.min(jump.start,end);
      };
      previewVideo.addEventListener('loadedmetadata',onMetadata,{once:true});
      $('playbackDialog').addEventListener('close',()=>previewVideo.removeEventListener('loadedmetadata',onMetadata),{once:true});
    }
    await startPlayback();
  }catch(e){if(generation===player.generation)playbackMessage(e.message,true);}
}
$('taskList').addEventListener('click',e=>{
  const button=e.target.closest('[data-action="preview-video"]');if(button)openPlayback(Number(button.dataset.id));
});
$('playbackPart').addEventListener('change',()=>{
  const f=player.files[Number($('playbackPart').value)];if(f)$('playbackDownload').href=fileDownloadUrl(f);
  startPlayback();
});
$('playbackRetry').addEventListener('click',()=>startPlayback(player.mode==='original'));
$('playbackOriginal').addEventListener('click',async()=>{
  if(player.originalPrompt)return;
  const generation=player.generation;player.originalPrompt=true;
  try{
    const answer=await confirmAction('播放原画质？','原片码率可能较高，会增加NAS上传带宽和当前设备流量；能否播放取决于设备支持。','播放原画质');
    if(answer&&generation===player.generation&&$('playbackDialog').open)startPlayback(true);
  }finally{player.originalPrompt=false;}
});
$('playbackEconomy').addEventListener('click',()=>startPlayback());
$('playbackVolume').addEventListener('input',()=>setPreviewVolume($('playbackVolume').value));
previewVideo.addEventListener('volumechange',()=>{
  const value=previewVideo.muted?0:Math.round(previewVideo.volume*100);
  $('playbackVolume').value=value;$('playbackVolumeValue').textContent=`${value}%`;
});
previewVideo.addEventListener('playing',()=>{
  if(player.stats){if(player.stats.first===null)player.stats.first=performance.now()-player.stats.start;player.stats.seek=false;endWait();renderPlaybackStats();}
  player.pendingPlay=false;endWait();playbackMessage(player.mode==='original'?'原画质播放中':'省流预览播放中');
});
previewVideo.addEventListener('waiting',()=>{
  const s=player.stats;if(s&&s.first!==null&&!s.seek&&!previewVideo.seeking&&!previewVideo.paused&&s.wait===null){s.count++;s.wait=performance.now();}
  renderPlaybackStats();playbackMessage(player.mode==='preview'?'正在准备此位置的预览…':player.mode==='prepared'?'正在缓冲省流预览…':'正在缓冲原片…');
});
previewVideo.addEventListener('timeupdate',renderPlaybackStats);
previewVideo.addEventListener('seeking',seekPreview);
previewVideo.addEventListener('pause',()=>{
  endWait();renderPlaybackStats();
  if(player.opening||player.pendingPlay||player.seeking||!$('playbackDialog').open)return;
  if(player.hls?.media?.ended)return;
  if(player.hls){player.hls.stopLoad();player.stoppedForPause=true;}heartbeat(false);playbackMessage('已暂停');
});
previewVideo.addEventListener('play',async()=>{
  if(player.opening||player.seeking||!player.session)return;
  if(await heartbeat(true)&&!previewVideo.paused&&player.stoppedForPause){player.stoppedForPause=false;player.hls?.startLoad(-1);}
});
previewVideo.addEventListener('error',()=>{
  if(!previewVideo.getAttribute('src'))return;
  player.pendingPlay=false;heartbeat(false);$('playbackRetry').hidden=false;
  playbackMessage(player.mode==='original'?'当前浏览器无法播放此原片，可返回省流预览或下载后播放':'预览播放失败，请重试',true);
});
$('playbackDialog').addEventListener('close',()=>{++player.generation;player.pendingPlay=false;releasePlayback();});
window.addEventListener('pagehide',releasePlayback);
document.addEventListener('visibilitychange',()=>{if(document.hidden&&$('playbackDialog').open)previewVideo.pause();});
