'use strict';

const library={pane:'sources',id:null,data:null,page:1,selected:new Set(),revision:0,timer:null,edit:null,signature:'',writing:false};
const libraryModes={manual:'手动检查',notify:'网页提醒',auto:'自动下载新视频'};
const entryStates={pending:'未提交',active:'已入队',done:'任务已完成',attention:'需处理',unavailable:'不可选'};
const archiveDate=ts=>ts?new Date(ts*1000).toLocaleString('zh-CN',{hour12:false}):'尚未检查';
const libraryDialog=$('libraryDialog');
function libraryNotice(text,bad=false){message('libraryMessage',text,bad?'error':'success');}
function libraryPane(pane,focus){
  library.pane=pane;++library.revision;library.signature='';clearTimeout(library.timer);
  for(const [name,id] of Object.entries({sources:'librarySources',form:'libraryForm',entries:'libraryEntries'}))$(id).hidden=name!==pane;
  libraryNotice('');
  if(focus)$(focus).focus();
}
function syncLibraryChoice(){
  $('librarySubmit').disabled=library.writing||!library.selected.size;
  $('librarySubmit').textContent=library.selected.size?`下载所选 ${library.selected.size} 项`:'下载所选';
}
function renderLibrarySources(sources){
  const count=sources.reduce((n,s)=>n+s.unread,0);
  $('libraryUnread').hidden=!count;$('libraryUnread').textContent=count?`${count} 条更新`:'';
  $('librarySourceList').innerHTML=sources.map(s=>`<button type="button" class="library-source-row" data-source="${s.id}"><span class="platform-icon ${s.source.site==='bili'?'bili':'yt'}">${platformIcon(s.source.site)}</span><span><b>${esc(s.title)}</b><small>${esc(platformNames[s.source.site])} · ${libraryModes[s.mode]} · ${s.total} 项</small></span><span class="library-row-end">${s.unread?`<span class="badge">${s.unread} 条更新</span>`:''}<span aria-hidden="true">›</span></span></button>`).join('')||'<p class="library-empty">还没有保存归档来源。</p>';
}
let badgeBusy=false;
async function refreshLibraryBadge(){
  if(badgeBusy||connection.state!=='online'||document.hidden)return;
  badgeBusy=true;
  try{
    const response=await fetch('/api/archives',{cache:'no-store',credentials:'same-origin',signal:AbortSignal.timeout(5000)});
    if(!response.ok)return;
    const {sources}=await response.json(),n=sources.reduce((v,s)=>v+s.unread,0);
    $('libraryUnread').hidden=!n;$('libraryUnread').textContent=n?`${n} 条更新`:'';
  }catch{}finally{badgeBusy=false;}
}
async function refreshLibrary(){
  clearTimeout(library.timer);
  const revision=++library.revision,pane=library.pane,id=library.id;
  if(!libraryDialog.open||pane==='form')return;
  try{
    const data=await api(pane==='sources'?'/api/archives':`/api/archives/${id}?page=${library.page}&view=${$('libraryView').value}`);
    if(revision!==library.revision||!libraryDialog.open)return;
    const signature=JSON.stringify(data);
    if(signature!==library.signature){
      library.signature=signature;
      if(pane==='sources')renderLibrarySources(data.sources);
      else renderLibraryEntries(data);
    }
    if(pane==='entries'&&(data.source.requested||data.source.scanning))library.timer=setTimeout(refreshLibrary,1700);
    else if(pane==='entries')library.timer=setTimeout(refreshLibrary,9000);
  }catch(e){if(!e.superseded&&revision===library.revision)libraryNotice(e.message,true);}
}
function renderLibraryEntries(data){
  library.data=data;library.page=data.page;
  const s=data.source,c=data.counts;
  $('libraryEntryTitle').textContent=s.title;
  $('librarySourceStatus').textContent=[libraryModes[s.mode],s.scanning?'正在检查…':s.requested?'等待检查…':archiveDate(s.checked),`${c.pending} 未提交 · ${c.active} 已入队 · ${c.done} 已完成 · ${c.attention} 需处理`].join(' · ');
  message('libraryScanError',s.error||(s.limited?'来源达到 5000 项上限。本次保留已读取条目，不会自动入队。':''),'error');
  $('libraryCheck').disabled=library.writing||!!(s.requested||s.scanning);
  $('libraryRetry').hidden=!data.retryable;
  $('libraryPage').textContent=`第 ${data.page} / ${data.pages} 页`;
  $('libraryPrev').disabled=data.page<=1;$('libraryNext').disabled=data.page>=data.pages;
  $('librarySelectPage').disabled=!data.entries.some(r=>r.state==='pending');
  for(const e of data.entries)if(e.state!=='pending')library.selected.delete(e.id);
  const focus=document.activeElement?.dataset?.entry;
  $('libraryEntryList').innerHTML=data.entries.map(e=>`<div class="library-entry-row"><label><input type="checkbox" data-entry="${esc(e.id)}" ${library.selected.has(e.id)?'checked':''} ${e.state==='pending'?'':'disabled'}><span><b>${esc(e.title)}</b><small>${esc(e.record_removed?'原任务记录已移除，未自动重下':e.reason||e.author||e.id)}</small></span></label><div class="library-row-end"><span class="badge">${entryStates[e.state]}</span>${e.tasks.filter(t=>t.status).map(t=>`<button type="button" class="text-button" data-archive-task="${t.id}">#${t.id}</button>`).join('')}</div></div>`).join('')||`<p class="library-empty">${s.requested||s.scanning?'正在建立清单…':'没有符合条件的条目。'}</p>`;
  if(focus)[...$('libraryEntryList').querySelectorAll('input')].find(x=>x.dataset.entry===focus)?.focus({preventScroll:true});
  syncLibraryChoice();
}
function openLibrary(url=''){
  openDialog('libraryDialog');
  if(url){editLibrary(null,url);return;}
  library.id=null;libraryPane('sources');refreshLibrary();
}
function openLibrarySource(id){
  library.id=id;library.data=null;library.page=1;library.selected.clear();$('libraryView').value='all';
  $('libraryEntryTitle').textContent='读取来源…';$('libraryEntryList').replaceChildren();$('librarySourceStatus').textContent='';
  $('libraryCheck').disabled=true;$('libraryEdit').disabled=true;$('librarySubmit').disabled=true;$('libraryRemove').disabled=true;
  $('libraryScanError').hidden=true;$('libraryRetry').hidden=true;$('librarySelectPage').disabled=true;
  libraryPane('entries','libraryBack');return refreshLibrary().finally(()=>{$('libraryEdit').disabled=!library.data;$('libraryRemove').disabled=!library.data;});
}
function editLibrary(source=null,url=''){
  library.edit=source?.id||null;
  $('libraryFormTitle').textContent=source?'编辑来源':'添加来源';
  $('libraryName').value=source?.title||'';$('libraryUrl').value=source?.source.url||url;$('libraryUrl').readOnly=!!source;
  $('libraryMode').value=source?.mode||'manual';$('libraryInterval').value=source?.interval||360;
  renderResources('libraryItems',source?.items||model.settings?.items||['video','subtitle','cover','meta']);
  $('libraryMode').dispatchEvent(new Event('change'));libraryPane('form','libraryName');
}
document.querySelectorAll('[data-open-library]').forEach(b=>b.addEventListener('click',()=>openLibrary()));
$('addLibrarySource').addEventListener('click',()=>editLibrary());
$('libraryEdit').addEventListener('click',()=>{if(library.data)editLibrary(library.data.source);});
$('libraryBack').addEventListener('click',()=>openLibrary());
$('libraryFormCancel').addEventListener('click',()=>library.edit?openLibrarySource(library.edit):openLibrary());
$('libraryMode').addEventListener('change',()=>{
  $('libraryModeNote').hidden=$('libraryMode').value!=='auto';$('libraryInterval').disabled=$('libraryMode').value==='manual';
});
$('librarySourceList').addEventListener('click',event=>{
  const b=event.target.closest('[data-source]');if(b)openLibrarySource(Number(b.dataset.source));
});
$('libraryForm').addEventListener('submit',async event=>{
  event.preventDefault();const editing=library.edit,revision=library.revision;
  const data={title:$('libraryName').value,url:$('libraryUrl').value,mode:$('libraryMode').value,interval:Number($('libraryInterval').value),items:selectedResources('libraryItems')};
  if(!data.items.length){libraryNotice('请选择至少一种归档内容',true);return;}
  await busy($('librarySave'),'正在保存…',async()=>{
    try{
      if(data.mode==='auto'&&!(await confirmAction('启用自动下载？','仅在建立基线后下载新发现的视频。使用当前 NAS 保存设置和最高画质校验。','启用自动下载')))return;
      if(!libraryDialog.open||revision!==library.revision)return;
      const result=await api(editing?`/api/archives/${editing}/settings`:'/api/archives',data);
      if(libraryDialog.open&&revision===library.revision)await openLibrarySource(result.id);
    }catch(e){if(libraryDialog.open&&revision===library.revision)libraryNotice(e.message,true);}
  });
});
async function libraryAction(button,action,data={},after){
  const id=library.id;
  if(!id||library.writing)return;
  library.writing=true;
  try{
    await busy(button,'处理中…',async()=>{
      try{const result=await api(`/api/archives/${id}/${action}`,data,60000);if(libraryDialog.open&&library.id===id&&library.pane==='entries'){await after?.(result);await refreshLibrary();}}
      catch(e){if(library.id===id&&libraryDialog.open)libraryNotice(e.message,true);}
    });
  }finally{library.writing=false;}
  if(library.id===id&&library.pane==='entries'){
    syncLibraryChoice();$('libraryCheck').disabled=!!(library.data?.source.requested||library.data?.source.scanning);
  }
}
$('libraryCheck').addEventListener('click',()=>libraryAction($('libraryCheck'),'check'));
$('librarySubmit').addEventListener('click',()=>libraryAction($('librarySubmit'),'submit',{ids:[...library.selected]},result=>{
  library.selected.clear();syncLibraryChoice();libraryNotice(result.count?`已关联 ${result.count} 项，其中新建 ${result.created} 个任务`:'所选项已处理，没有重复入队');refreshLibraryBadge();
}));
$('libraryRetry').addEventListener('click',async()=>{
  if(await confirmAction('重试归档失败项？','本次最多重试 50 个已失败或取消的任务；不会重试已完成项。','重试失败项'))
    await libraryAction($('libraryRetry'),'retry',{},r=>libraryNotice(`已重新排队 ${r.count} 个任务`));
});
$('libraryRemove').addEventListener('click',async()=>{
  if(await confirmAction('移除归档来源？','停止此来源的检查，并移除归档清单。原任务与下载文件全部保留。','移除来源'))
    await libraryAction($('libraryRemove'),'remove',{},()=>{openLibrary();refreshLibraryBadge();});
});
function chooseArchiveEntry(input){
  if(input.checked&&library.selected.size>=50&&!library.selected.has(input.dataset.entry)){input.checked=false;return false;}
  if(input.checked)library.selected.add(input.dataset.entry);else library.selected.delete(input.dataset.entry);
  return true;
}
$('libraryEntryList').addEventListener('change',event=>{
  if(event.target.matches('[data-entry]')){if(!chooseArchiveEntry(event.target))libraryNotice('每批最多选择 50 项',true);syncLibraryChoice();}
});
$('libraryEntryList').addEventListener('click',event=>{
  const b=event.target.closest('[data-archive-task]');if(b){closeDialog('libraryDialog');openTaskDetail(Number(b.dataset.archiveTask));}
});
$('librarySelectPage').addEventListener('click',()=>{
  let limited=false;for(const input of $('libraryEntryList').querySelectorAll('input:not(:disabled)')){input.checked=true;if(!chooseArchiveEntry(input))limited=true;}
  if(limited)libraryNotice('每批最多选择 50 项',true);syncLibraryChoice();
});
$('libraryView').addEventListener('change',()=>{library.page=1;refreshLibrary();});
for(const [id,step] of [['libraryPrev',-1],['libraryNext',1]])$(id).addEventListener('click',()=>{library.page+=step;refreshLibrary();});
libraryDialog.addEventListener('close',()=>{++library.revision;clearTimeout(library.timer);});
const tasksHeading=$('tasksHeading').closest('.page-heading');
const taskHeadingActions=document.createElement('div');taskHeadingActions.className='button-row';tasksHeading.lastElementChild.before(taskHeadingActions);
taskHeadingActions.innerHTML=`<button type="button" class="secondary" id="taskOpenLibrary">${icon('archive')}归档与订阅</button>`;
taskHeadingActions.append(tasksHeading.lastElementChild);$('taskOpenLibrary').addEventListener('click',()=>openLibrary());
setInterval(refreshLibraryBadge,30000);refreshLibraryBadge();
window.addEventListener('bili-data-connected',refreshLibraryBadge);

const collectionShortcuts=document.createElement('div');collectionShortcuts.className='button-row collection-shortcuts';
collectionShortcuts.innerHTML=`<button type="button" class="secondary" id="collectionWatchLater">${icon('layers')}B 站稍后再看</button><button type="button" class="text-button" id="collectionFavorite">读取 B 站收藏夹</button><button type="button" class="text-button" id="collectionArchive">保存来源到归档</button>`;
$('collectionForm').after(collectionShortcuts);$('collectionForm').querySelector('label').textContent='UP 主 / 频道 / 合集 / 收藏夹链接';
$('collectionUrl').placeholder='粘贴空间、频道、合集或收藏夹链接';
$('collectionWatchLater').addEventListener('click',()=>{$('collectionUrl').value='https://www.bilibili.com/watchlater/';$('collectionForm').requestSubmit();});
$('collectionFavorite').addEventListener('click',()=>{
  if(!/(?:[?&]fid=[0-9]+|\/ml[0-9]+)/.test($('collectionUrl').value)){
    $('collectionUrl').focus();$('collectionUrl').select();message('collectionError','请贴入具体收藏夹的链接（含 fid 或 ml 编号）','error');return;
  }
  $('collectionForm').requestSubmit();
});
$('collectionArchive').addEventListener('click',()=>{const url=$('collectionUrl').value.trim();closeDialog('collectionDialog');openLibrary(url);if(!url)editLibrary();});

const detailExtras=document.createElement('section');detailExtras.className='detail-extras';
detailExtras.innerHTML=`<div id="detailTimeline" hidden><div class="section-label"><h3>任务进度</h3><span id="detailPhaseState" class="badge"></span></div><ol id="detailPhaseTrace" class="phase-trace"></ol><p id="detailPhaseProgress" class="help"></p></div><div id="detailRemedy" class="task-remedy" hidden><div><b id="detailRemedyTitle"></b><p id="detailRemedyText" class="help"></p></div><button type="button" class="secondary" id="detailRemedyAction"></button></div><button type="button" class="secondary" id="detailOpenReading" hidden>${icon('layers')}字幕与章节</button>`;
$('detailResults').before(detailExtras);
const remedies={
  authentication:['检查账号权限','确认对应平台已登录，再对原任务重试。','打开平台账号'],
  storage:['检查保存位置','请检查目录权限、NAS 挂载和剩余空间。','查看存储设置'],
  extractor:['检查下载内核','解析或格式可能变化；先检查内核版本，再决定是否重试。','查看下载服务'],
  access_403:['平台拒绝了请求','403 不等于 Cookie 已失效。核对网络、代理和账号状态后再重试。','查看下载服务'],
  rate_limit:['平台请求受限','等待平台限流解除后再重试。','查看网络设置'],
  network:['连接中断','确认网络或代理恢复后，再重试原任务。','重试原任务'],
  processing:['本地处理失败','先检查下方日志与已有文件。重试会保留已完成资源。','查看运行日志'],
  unavailable:['影片或指定资源不可用','在原站核对内容、权限或可用分 P。','查看运行日志'],
  unknown:['原因尚未确认','查看任务日志与可选的排错建议。','查看运行日志'],
};
let detailForRemedy=null,detailExtrasSignature='';
$('taskDialog').addEventListener('task-details-reset',()=>{
  detailForRemedy=null;detailExtrasSignature='';for(const id of ['detailRemedy','detailTimeline','detailOpenReading'])$(id).hidden=true;
});
$('taskDialog').addEventListener('task-details-update',({detail:t})=>{
  detailForRemedy=t;
  const signature=JSON.stringify([t.phase_trace,t.phase,t.phase_label,t.progress,t.status,t.failure_category,t.files?.map(f=>f.name)]);
  if(signature===detailExtrasSignature)return;detailExtrasSignature=signature;
  let steps=[];try{steps=JSON.parse(t.phase_trace||'[]');}catch{}
  steps=steps.filter(x=>x.phase!=='waiting_download'&&x.phase!=='waiting_local').slice(-6);
  if(!steps.length&&t.phase_label)steps=[{label:t.phase_label,phase:t.phase}];
  if(t.phase_label&&steps.at(-1)?.label!==t.phase_label&&activeStates.has(t.status))steps.push({label:t.phase_label,phase:t.phase});
  $('detailTimeline').hidden=!steps.length;
  $('detailPhaseState').textContent=taskStatus(t);
  $('detailPhaseTrace').innerHTML=steps.map((x,i)=>`<li ${i===steps.length-1&&activeStates.has(t.status)?'aria-current="step"':''}><span>${esc(x.label)}</span></li>`).join('');
  $('detailPhaseProgress').textContent=t.progress===t.phase_label?'':t.progress||'';
  const remedy=Object.hasOwn(remedies,t.failure_category)?remedies[t.failure_category]:null;$('detailRemedy').hidden=!remedy;
  if(remedy){$('detailRemedyTitle').textContent=remedy[0];$('detailRemedyText').textContent=remedy[1];$('detailRemedyAction').textContent=remedy[2];}
  $('detailOpenReading').hidden=!['done','partial'].includes(t.status)||!t.files?.some(f=>f.kind==='subtitle'&&/\.(srt|vtt)$/i.test(f.name)||f.kind==='metadata');
});
$('detailRemedyAction').addEventListener('click',async()=>{
  const t=detailForRemedy;if(!t)return;
  const category=t.failure_category;
  if(category==='network'){
    await busy($('detailRemedyAction'),'正在排队…',async()=>{try{await api(`/api/tasks/${t.id}/retry`,{});toast('已重新加入队列');refreshTasks();await refreshDetail();}catch(e){toast(e.message,true);}});return;
  }
  if(['authentication','extractor','access_403','storage','rate_limit'].includes(category)){
    closeDialog('taskDialog');
    const route=['storage','rate_limit'].includes(category)?'settings':'accounts';
    if(route==='settings')setSettingsTab(category==='storage'?'storage':'accounts');
    location.hash=route;
    if(route==='accounts')requestAnimationFrame(()=>requestAnimationFrame(()=>{
      const card=category==='authentication'?[...document.querySelectorAll('[data-account-platform]')].find(x=>x.dataset.accountPlatform===t.platform):document.querySelector('.service-card');
      card?.scrollIntoView({block:'start'});card?.querySelector('button:not(:disabled)')?.focus({preventScroll:true});
    }));
    return;
  }
  const logs=$('detailLogs');logs.parentElement.open=true;logs.scrollIntoView({block:'nearest'});logs.tabIndex=-1;logs.focus({preventScroll:true});
});

const reading={id:null,value:null,revision:0,title:'',jumps:[]};
function timeStamp(seconds){const i=Math.floor(seconds);return [Math.floor(i/3600),Math.floor(i/60)%60,i%60].map(x=>String(x).padStart(2,'0')).join(':');}
function readingTime(row,path,text){
  if(!path)return `<span class="reading-time">${timeStamp(row.start)}</span>`;
  const index=reading.jumps.push({path,start:row.start})-1;
  return `<button type="button" class="text-button reading-time" data-reading-jump="${index}" aria-label="预览 ${timeStamp(row.start)}${text?' '+esc(text):''}">${timeStamp(row.start)}</button>`;
}
function repaintReading(){
  const data=reading.value;if(!data)return;
  reading.jumps=[];
  const query=$('readingSearch').value.trim().toLowerCase();
  $('readingChapterBox').hidden=!data.chapters.length;
  $('readingChapters').innerHTML=data.chapters.map(c=>`<div>${readingTime(c,c.video,c.title)}<span>${esc(c.title)}</span></div>`).join('');
  const paragraphs=data.paragraphs.filter(r=>r.text.toLowerCase().includes(query));
  $('readingCount').textContent=`${paragraphs.length} / ${data.paragraphs.length} 段`;
  $('readingParagraphs').innerHTML=paragraphs.map(r=>`<div>${readingTime(r,data.selected?.video)}<p>${esc(r.text)}</p></div>`).join('')||'<p class="help">没有符合条件的字幕段落。</p>';
  $('exportReading').hidden=!data.paragraphs.length;
}
async function loadReading(track=null){
  const revision=++reading.revision,id=reading.id;
  $('readingControls').hidden=true;$('readingChapterBox').hidden=true;$('exportReading').hidden=true;
  message('readingMessage','正在读取已保存资料…');
  try{
    let result=await api(`/api/tasks/${id}/reading`+(track?'?track='+encodeURIComponent(track):''));
    if(revision!==reading.revision||!$('readingDialog').open)return;
    if(!track&&result.tracks.length){
      reading.value=result;
      $('readingTrack').innerHTML=result.tracks.map(t=>`<option value="${esc(t.name)}">${esc(t.name)}</option>`).join('');
      const first=result.tracks[0].name;
      result=await api(`/api/tasks/${id}/reading?track=`+encodeURIComponent(first));
    }
    if(revision!==reading.revision||!$('readingDialog').open)return;
    reading.value=result;
    $('readingTrack').innerHTML=result.tracks.map(t=>`<option value="${esc(t.name)}">${esc(t.name)}</option>`).join('');
    if(result.selected)$('readingTrack').value=result.selected.name;
    $('readingControls').hidden=!result.tracks.length;
    message('readingMessage',!result.chapters.length&&!result.tracks.length?'没有可读的 SRT、VTT 字幕或章节。':'');repaintReading();
  }catch(e){if(revision===reading.revision&&!e.superseded){
    if(reading.value){reading.value={...reading.value,paragraphs:[],selected:null};repaintReading();}
    $('readingControls').hidden=!$('readingTrack').options.length;message('readingMessage',e.message,'error');
  }}
}
$('detailOpenReading').addEventListener('click',()=>{
  if(!detailForRemedy)return;
  reading.id=detailForRemedy.id;reading.title=detailForRemedy.title||'字幕阅读稿';reading.value=null;
  $('readingTitle').textContent=reading.title;$('readingSearch').value='';$('readingTrack').replaceChildren();
  openDialog('readingDialog');loadReading();
});
$('readingTrack').addEventListener('change',()=>loadReading($('readingTrack').value));
$('readingSearch').addEventListener('input',repaintReading);
$('readingDialog').addEventListener('close',()=>{++reading.revision;});
$('readingDialog').addEventListener('click',event=>{
  const b=event.target.closest('[data-reading-jump]');if(!b)return;const jump=reading.jumps[Number(b.dataset.readingJump)];
  if(jump)openPlayback(reading.id,jump);
});
$('exportReading').addEventListener('click',()=>{
  if(!reading.value?.paragraphs.length||!reading.value.selected)return;
  const link=document.createElement('a');
  link.href=`/api/tasks/${reading.id}/reading?format=markdown&track=${encodeURIComponent(reading.value.selected.name)}`;
  link.download='transcript.md';$('readingDialog').append(link);link.click();link.remove();
});
