'use strict';

const UI_VERSION = '20261201.1';
const UI_REVISION = '20261201.1';
const $ = id => document.getElementById(id);
const names = {video:'视频', audio:'音频', subtitle:'字幕', danmaku:'弹幕 / 聊天', cover:'封面', comment:'评论', meta:'简介与元数据'};
const platformNames={bili:'B 站',youtube:'YouTube',twitter:'Twitter / X',tiktok:'TikTok',douyin:'抖音'};
function platformMark(t){return {bili:'B',yt:'Y',twitter:'X',tiktok:'T',douyin:'抖'}[source(t)];}
const stateNames = {queued:'排队中', running:'处理中', cancelling:'正在取消', done:'已完成', partial:'部分失败', failed:'失败', cancelled:'已取消'};
const phaseNames={preparing:'准备中',waiting_download:'等待下载',downloading:'下载中',waiting_local:'等待本地处理',processing:'本地处理中',waiting_folder:'等待同目录任务',retry_wait:'等待自动重试'};
function taskStatus(t){return t.status==='queued'&&t.retry_at?'等待自动重试':t.status==='running'?(phaseNames[t.phase]||'处理中'):(stateNames[t.status]||t.status);}
const activeStates = new Set(['queued', 'running', 'cancelling']);
const hasFinalFailure = task => ['failed', 'partial'].includes(task.status);
const taskError = task => hasFinalFailure(task)
  ? task.error || Object.values(task.results || {}).find(r => r.status === 'failed')?.note || ''
  : '';
function resourcePresentation(task, resource) {
  if (resource.status === 'failed' && !hasFinalFailure(task)) {
    return {label: activeStates.has(task.status) ? '处理中，结果待更新' : '未完成', note: '', failed: false};
  }
  return {label: {ok:'完成',none:'无内容',failed:'失败',limited:'画质受限'}[resource.status] || resource.status,
    note: resource.note || '', failed: resource.status === 'failed'};
}
const paths = {
  archive:'M4 8.5h16v11H4zM4 8.5 6.5 4h11L20 8.5M9 12h6',
  download:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  tasks:'M8 6h12M8 12h12M8 18h12M3 6h.01M3 12h.01M3 18h.01',
  account:'M20 21v-2a7 7 0 0 0-14 0v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8',
  settings:'m9 3-1 3-3 1-2 5 2 5 3 1 1 3h6l1-3 3-1 2-5-2-5-3-1-1-3ZM12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8',
  folder:'M3 7V4h6l2 3h10v13H3Z',
  // Lucide RefreshCw, ISC notice in vendor/lucide-refresh-license.txt.
  refresh:'M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8 M21 3v5h-5 M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16 M8 16H3v5',
  plus:'M12 5v14M5 12h14', close:'m6 6 12 12M18 6 6 18',
  'chevron-down':'m6 9 6 6 6-6',
  search:'M21 21l-5-5M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14',
  shield:'m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6ZM8 12l3 3 5-6',
  server:'M3 3h18v7H3ZM3 14h18v7H3ZM7 6h.01M7 17h.01',
  layers:'m12 3 10 5-10 5L2 8ZM2 12l10 5 10-5M2 16l10 5 10-5',
  sliders:'M4 6h7m4 0h5M4 12h2m4 0h10M4 18h10m4 0h2M11 3v6M6 9v6m8 0v6',
  comment:'M21 4H3v13h5l4 4 4-4h5ZM7 9h10M7 13h6',
};
function icon(name) { return `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[name] || paths.tasks}"/></svg>`; }
document.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML = icon(el.dataset.icon); });
function platformIcon(name){
  const svg=content=>`<svg class="platform-svg" data-platform="${name}" aria-hidden="true" viewBox="0 0 24 24">${content}</svg>`;
  if(name==='twitter')return svg('<path fill="currentColor" d="M18.9 3H22l-6.8 7.8L23.2 21h-6.3l-5-6.5L6.2 21H3l7.4-8.5L2.7 3h6.5l4.5 5.9L18.9 3ZM17.9 19h1.7L8.2 5H6.4l11.5 14Z"/>');
  if(name==='tiktok'||name==='douyin')return svg('<path fill="none" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round" d="M14 4v12a4 4 0 1 1-4-4M14 4c.6 3.1 2.4 5 5 5"/>'+(name==='tiktok'?'<path fill="none" stroke="#25b9c2" stroke-width="1.2" stroke-linecap="round" d="M12.1 5.4v10.8a2.3 2.3 0 1 1-2.7-2.3"/>':'<path fill="none" stroke="#f15b7e" stroke-width="1.2" stroke-linecap="round" d="M15.7 4.8c.6 1.5 1.7 2.5 3.2 2.8M10 20a3.8 3.8 0 0 0 5.7-3.3v-6"/>'));
  if(name==='youtube')return '<svg class="platform-svg" aria-hidden="true" viewBox="0 0 24 24"><path class="platform-fill" d="M21.6 7.2a2.8 2.8 0 0 0-2-2C17.8 4.7 12 4.7 12 4.7s-5.8 0-7.6.5a2.8 2.8 0 0 0-2 2A29 29 0 0 0 1.9 12a29 29 0 0 0 .5 4.8 2.8 2.8 0 0 0 2 2c1.8.5 7.6.5 7.6.5s5.8 0 7.6-.5a2.8 2.8 0 0 0 2-2 29 29 0 0 0 .5-4.8 29 29 0 0 0-.5-4.8Z"/><path class="platform-cut" d="m10 9 5 3-5 3Z"/></svg>';
  return '<svg class="platform-svg" aria-hidden="true" viewBox="0 0 24 24"><g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="6" width="18" height="14" rx="3"/><path d="m7 2 3 4m7-4-3 4M7 11l2 1m8-1-2 1M9 16h6M7 20v1m10-1v1"/></g></svg>';
}
document.querySelectorAll('.platform-icon').forEach(el=>{el.innerHTML=platformIcon(el.dataset.platformIcon|| (el.classList.contains('yt')?'youtube':'bili'));});
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const model = {route:'download', tasks:[], settings:null, dirty:false, filter:'all', detail:null, detailSignature:'',
  taskSignature:'', browser:null, browserSeq:0, qrGeneration:0, qrTimer:null, refreshing:false, statusBusy:false,
  saving:false, formTouched:false, lastRule:'sFb', toastTimer:null,
  previewJobs:[], previewTimer:null, preview:null, previewDraft:null, previewActive:null, previewSubmitting:false,
  page:1,pageSize:20,anchor:null,listing:null,taskRequest:0,searchTimer:null,routeRequest:0,
  detailFiles:[],fileLimit:50,settingsRequest:0,statusRequest:0,queueRequest:0};
const connection={state:'connecting',promise:null,timer:null,attempt:0,epoch:0,reads:new Set(),detail:''};

function renderConnection(){
  const state=connection.state,busy=!!connection.promise;
  $('connectionText').textContent=({online:'服务已连接',connecting:'正在连接',offline:'网络不可达',https:'HTTPS 连接失败',degraded:'服务响应异常',auth:'需要登录'})[state];
  $('connectionDot').className='status-dot'+(state==='online'?'':state==='connecting'?' pending':' offline');
  $('connectionNotice').hidden=state==='online'||state==='connecting'&&!connection.attempt;
  $('connectionTitle').textContent=state==='auth'?'服务可达，但登录已失效':state==='https'?'浏览器未能建立 HTTPS 连接':state==='degraded'?'服务在线，但接口没有正常响应':state==='connecting'?'正在重新连接服务…':'暂时无法连接服务';
  $('connectionHelp').textContent=state==='auth'?'在新标签页重新登录，回到这里点重连。当前输入会保留。':state==='https'?'请打开健康检查查看浏览器提示。若提示证书不受信任或域名不匹配，需要修复入口证书。当前输入会保留，页面会自动重试。':state==='degraded'?'健康检查成功，但登录接口返回异常。可以稍后重试，当前页面内容已保留。':state==='offline'?'健康检查也无法访问。请检查网络或服务入口，页面会自动重试。':'已保留当前输入和列表。页面会自动重连，也可以立即重试。';
  $('connectionDetail').textContent=connection.detail||'';
  $('connectionCertificateHelp').href=new URL('/health',location.href).href;
  $('connectionCertificateHelp').hidden=state!=='https';
  $('connectionLogin').hidden=state!=='auth';
  $('refreshLabelText').textContent=busy?'连接中…':state==='online'?'刷新':'重连';
  $('refreshButton').disabled=busy;$('reconnectButton').disabled=busy;$('refreshButton').classList.toggle('is-busy',busy);$('reconnectButton').classList.toggle('is-busy',busy);
  $('reconnectButton').textContent=busy?'连接中…':state==='auth'?'我已登录，重连':'立即重连';
  document.querySelector('.connection').setAttribute('aria-busy',String(busy));
}
function connectionFailed(state){
  if(connection.state==='auth'&&state!=='auth')return;
  connection.state=state;connection.detail='';renderConnection();
  if(state==='auth'){clearTimeout(connection.timer);connection.timer=null;}
  else scheduleReconnect();
}
function scheduleReconnect(){
  if(connection.timer||connection.state==='auth')return;
  const delay=Math.min(30000,2000*2**Math.min(connection.attempt,4));
  connection.timer=setTimeout(()=>{connection.timer=null;if(!document.hidden)reconnect();else scheduleReconnect();},delay);
}
async function connectionProbe(timeout=8000){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeout);
  try{
    let response;
    try{response=await fetch('/health?ui_probe='+Date.now(),{cache:'no-store',credentials:'omit',signal:controller.signal});}
    catch(error){
      error.connectionStage='health';
      // Fetch does not expose TLS details. Do not diagnose a certificate error
      // from TypeError alone, and keep timeouts/offline events distinct.
      error.httpsTransportFailure=location.protocol==='https:'&&navigator.onLine!==false&&error instanceof TypeError;
      throw error;
    }
    if(!response.ok){const error=Error('健康检查返回 HTTP '+response.status);error.status=response.status;error.connectionStage=response.status===401?'auth':'health';throw error;}
    let health;try{health=await response.json();}catch{const error=Error('健康检查返回了无法读取的数据');error.connectionStage='health';throw error;}
    if(health.ok!==true){const error=Error('健康检查未确认服务正常');error.connectionStage='health';throw error;}
    try{response=await fetch('/api/settings?ui_probe='+Date.now(),{cache:'no-store',credentials:'same-origin',signal:controller.signal});}
    catch(error){error.connectionStage='auth';throw error;}
    if(response.status===401){const error=Error('登录会话已失效');error.status=401;error.connectionStage='auth';throw error;}
    if(!response.ok){const error=Error('登录接口返回 HTTP '+response.status);error.status=response.status;error.connectionStage='auth';throw error;}
    try{await response.json();}catch{const error=Error('登录接口返回了无法读取的数据');error.connectionStage='auth';throw error;}
    return health;
  }finally{clearTimeout(timer);}
}

const themeMedia=matchMedia('(prefers-color-scheme: dark)');
let themeChoice='auto';try{themeChoice=localStorage.getItem('ba-theme')||'auto';}catch{}
function applyTheme(choice=themeChoice){
  themeChoice=['light','dark','auto'].includes(choice)?choice:'auto';
  const actual=themeChoice==='auto'?(themeMedia.matches?'dark':'light'):themeChoice;
  document.documentElement.dataset.theme=actual;
  document.querySelector('meta[name="theme-color"]').content=actual==='dark'?'#141414':'#fafafa';
  document.querySelectorAll('[data-theme-choice]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.themeChoice===themeChoice)));
}
applyTheme();themeMedia.addEventListener('change',()=>{if(themeChoice==='auto')applyTheme();});
$('themeChoices').addEventListener('click',e=>{const b=e.target.closest('[data-theme-choice]');if(!b)return;applyTheme(b.dataset.themeChoice);try{localStorage.setItem('ba-theme',themeChoice);}catch{toast('此浏览器未允许保存主题，但本次切换已生效');}});
window.addEventListener('storage',e=>{if(e.key==='ba-theme')applyTheme(e.newValue||'auto');});

function message(id, text, type='') {
  const el = $(id); el.textContent = text || ''; el.hidden = !text;
  if (type) el.className = `inline-message ${type}`;
}
function toast(text, bad=false) {
  clearTimeout(model.toastTimer); $('toast').textContent = text; $('toast').className = 'toast' + (bad?' bad':'');
  $('toast').hidden = false; model.toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4500);
}
async function busy(button, label, action) {
  if (button.disabled) return;
  const before = button.innerHTML; button.disabled = true; button.textContent = label;
  try { return await action(); } finally { button.disabled = false; button.innerHTML = before; }
}
async function api(path, data, timeout=25000) {
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), timeout),epoch=connection.epoch;
  const reading=data===undefined;if(reading)connection.reads.add(ctrl);
  try {
    const response = await fetch(path, {signal:ctrl.signal, cache:'no-store', credentials:'same-origin',
      ...(data === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)})});
    if(response.status===401){const error=Error('网页登录已失效，请重新登录后重连');error.status=401;throw error;}
    let value; try { value = await response.json(); } catch {const error=Error('服务返回异常，请重连后重试');error.connectionFailure=true;throw error;}
    if (!response.ok) {
      const error = Error(value.error || `请求失败（${response.status}）`);
      error.status = response.status; throw error;
    }
    if(reading&&epoch!==connection.epoch){const error=Error('旧请求已取消');error.superseded=true;throw error;}
    return value;
  } catch (e) {
    if(reading&&epoch!==connection.epoch){const error=Error('已重新连接，旧请求已取消');error.superseded=true;throw error;}
    if(e.status===401)connectionFailed('auth');
    // The application also uses JSON 502 for individual operation errors;
    // that alone does not mean the whole service is unreachable.
    else if(e.name==='AbortError'||e instanceof TypeError||e.connectionFailure||[503,504].includes(e.status))connectionFailed('offline');
    if (e.name === 'AbortError') throw Error(data===undefined?'请求超时，可在页面内重连':'请求超时，操作结果未确认；请先查看结果，勿重复提交');
    if (e instanceof TypeError) throw Error(data===undefined?'暂时无法连接服务，正在自动重连':'连接中断，操作结果未确认；请先查看结果，勿重复提交');
    throw e;
  } finally { clearTimeout(timer);connection.reads.delete(ctrl); }
}

function openDialog(id) { if (!$(id).open) $(id).showModal(); }
function closeDialog(id) { $(id).close(); }
document.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => closeDialog(b.dataset.close)));
document.querySelectorAll('dialog').forEach(d => d.addEventListener('click', e => {
  const box=d.getBoundingClientRect();
  if(e.target===d && (e.clientX<box.left||e.clientX>box.right||e.clientY<box.top||e.clientY>box.bottom))d.close();
}));
function confirmAction(title, text, label='确认', options={}) {
  return new Promise(resolve => {
    $('confirmTitle').textContent=title; $('confirmText').textContent=text; $('confirmYes').textContent=label;
    $('confirmFilesOption').hidden=!options.fileChoice;
    $('confirmDeleteFiles').checked=false;
    $('confirmDeleteFiles').onchange=()=>{
      $('confirmYes').textContent=$('confirmDeleteFiles').checked?'移除记录并删除文件':label;
    };
    let answer=false;
    $('confirmYes').onclick=()=>{answer=true; closeDialog('confirmDialog');};
    $('confirmNo').onclick=()=>closeDialog('confirmDialog');
    $('confirmDialog').addEventListener('close',()=>resolve(options.fileChoice?
      (answer?{delete_files:$('confirmDeleteFiles').checked}:null):answer),{once:true});
    openDialog('confirmDialog'); $('confirmNo').focus();
  });
}
function applyRoute(route, focus=false) {
  model.route=route;
  for(const name of ['download','tasks','accounts','settings'])$('page-'+name).hidden=name!==route;
  document.querySelectorAll('[data-route]').forEach(a=>{
    if(a.dataset.route===route)a.setAttribute('aria-current','page'); else a.removeAttribute('aria-current');
  });
  document.title=({download:'新建下载',tasks:'下载任务',accounts:'账号与服务',settings:'设置'}[route])+' · 视频资料下载';
  $('currentPage').textContent=({download:'下载',tasks:'任务',accounts:'账号与服务',settings:'设置'})[route];
  $('previewReturn').hidden=route==='download'||!model.previewJobs.length;
  if(focus){window.scrollTo(0,0);$('content').focus({preventScroll:true});}
}
async function routeChanged() {
  if(model.routeConfirm)return;
  const request=++model.routeRequest;
  const route=location.hash.slice(1), next=['download','tasks','accounts','settings'].includes(route)?route:'download';
  if(next===model.route)return;
  if(model.route==='settings'&&model.dirty){
    model.routeConfirm=true;
    const discard=await confirmAction('设置尚未保存','离开后放弃本次修改，还是留在这里继续编辑？','放弃并离开');
    model.routeConfirm=false;
     if(request!==model.routeRequest)return;
     if(!discard){history.replaceState(null,'','#settings');return;}
     fillSettings(model.settings);
     history.replaceState(null,'','#'+next);
  }
  applyRoute(next,true);
  if(next==='tasks'){refreshTasks();refreshQueues();}
  if(next==='accounts'||next==='settings')refreshStatus();
}
window.addEventListener('hashchange',routeChanged);
window.addEventListener('beforeunload',e=>{if(model.dirty){e.preventDefault();e.returnValue='';}});

function renderResources(id, selected) {
  $(id).innerHTML=Object.entries(names).map(([key,label])=>`<label class="resource-option"><input type="checkbox" value="${key}" ${selected.includes(key)?'checked':''}><span>${label}</span></label>`).join('');
  if(id==='items')renderDownloadSelection();
}
function renderDownloadSelection(){
  const items=selectedResources('items');
  $('downloadSelection').textContent=items.length===Object.keys(names).length?'完整归档 · 全部 7 类内容':items.length?items.map(k=>names[k]).join('、'):'尚未选择保存内容';
  $('selectAllItems').textContent=items.length===Object.keys(names).length?'取消全选':'全选';
  document.querySelectorAll('[data-preset]').forEach(b=>b.setAttribute('aria-pressed',String(
    JSON.stringify([...({all:Object.keys(names),watch:['video','subtitle','cover'],audio:['audio','subtitle','cover','meta'],text:['subtitle','comment','meta']}[b.dataset.preset])].sort())===JSON.stringify([...items].sort()))));
}
function selectedResources(id){return [...$(id).querySelectorAll('input:checked')].map(x=>x.value);}
function countLinks(){const n=$('urls').value.split(/\r?\n/).filter(x=>x.trim()).length;$('linkCount').textContent=`${n} 条链接`;}
$('urls').addEventListener('input',countLinks);
$('items').addEventListener('change',()=>{model.formTouched=true;message('downloadError','');renderDownloadSelection();});
$('selectAllItems').addEventListener('click',()=>{
  const inputs=[...$('items').querySelectorAll('input')], check=inputs.some(x=>!x.checked);
  inputs.forEach(x=>x.checked=check); model.formTouched=true;renderDownloadSelection();
});
document.querySelectorAll('[data-preset]').forEach(b=>b.addEventListener('click',()=>{
  const set={all:Object.keys(names),watch:['video','subtitle','cover'],audio:['audio','subtitle','cover','meta'],text:['subtitle','comment','meta']}[b.dataset.preset];
  renderResources('items',set);model.formTouched=true;
}));
$('downloadForm').addEventListener('submit',async e=>{
  e.preventDefault(); const urls=$('urls').value.trim(), items=selectedResources('items');
  message('downloadError','');message('downloadSuccess','');
  if(!urls){message('downloadError','请先输入视频链接','error');$('urls').focus();return;}
  if(urls.split(/\r?\n/).filter(x=>x.trim()).length>50){message('downloadError','一次最多提交 50 条链接','error');return;}
  if(!items.length){message('downloadError','请至少选择一种保存内容','error');$('downloadOptions').open=true;$('items').querySelector('input').focus();return;}
  if(!urls.includes('\n')&&/https?:\/\/(?:space\.bilibili\.com\/|(?:www\.|m\.)?bilibili\.com\/(?:watchlater(?:[/?#]|$)|(?:list\/|medialist\/detail\/)?ml\d+)|(?:www\.|m\.)?youtube\.com\/(?:@|channel\/|c\/|user\/|playlist\?))/.test(urls)){
    $('collectionUrl').value=urls;openDialog('collectionDialog');$('collectionForm').requestSubmit();return;
  }
  const sentText=$('urls').value;
  await busy($('submitDownload'),'正在提交解析…',async()=>{
    try{
      const draft={sentText,items:[...items],allow_lower:$('allowLower').checked};
      const lines=urls.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
      if(items.includes('video')&&lines.every(s=>/^https?:\/\/(?:www\.|m\.)?bilibili\.com\/video\/(?:BV[\w]+|av\d+)\/?\?p=\d+(?:&[^\s]*)?$/.test(s)||/^https?:\/\/(?:youtu\.be\/|(?:www\.|m\.)?youtube\.com\/(?:watch\?|shorts\/|embed\/))/.test(s))){
        const known=await api('/api/tasks/existing',{entries:lines.map(url=>({url})),items}).catch(()=>null);
        if(known?.fully_covered?.length===lines.length){showSubmission({created_ids:[],ids:[],duplicates:known.duplicates});return;}
      }
      const r=await api('/api/previews',{urls});
      model.previewJobs.push({id:r.id,draft,data:r,choices:{},notified:false,error:'',expired:false});
      savePreviewJobs();renderPreviewJobs();$('previewJobs').open=true;
      if($('urls').value===sentText){$('urls').value='';countLinks();}
      toast('已加入后台解析，可以继续操作其他页面');
    }catch(error){const text=error.status===404?'当前线上版本不支持链接预览，请更新服务到 '+UI_VERSION:error.message;message('downloadError',text,'error');}
  });
});

// Only receipt IDs, input/options and selections stay in this tab. Media URLs and
// credentials are never stored. The server keeps resolving when the dialog closes.
const PREVIEW_STORAGE='ba-background-previews-v1';
function savePreviewJobs(){
  try{sessionStorage.setItem(PREVIEW_STORAGE,JSON.stringify(model.previewJobs.map(({id,draft,choices,notified,expired})=>({id,draft,choices,notified,expired}))));}
  catch{message('previewStorageNote','浏览器无法保存解析记录；本页仍可使用，刷新后需重新解析。','error');}
}
function restorePreviewJobs(){
  try{const saved=JSON.parse(sessionStorage.getItem(PREVIEW_STORAGE)||'[]');
    if(Array.isArray(saved))model.previewJobs=saved.filter(j=>/^[\w-]{20,64}$/.test(j?.id)&&typeof j.draft?.sentText==='string'&&Array.isArray(j.draft?.items))
      .slice(-50).map(j=>({...j,choices:j.choices||{},data:null,error:''}));
  }catch{}
  renderPreviewJobs();
}
function previewJobText(job){
  if(job.expired)return '结果已过期或服务已重启，请重新解析';
  if(job.error)return job.error+'；稍后自动检查';
  const p=job.data;
  if(!p)return '正在恢复解析进度…';
  const ok=p.entries.filter(x=>x.status==='ok').length;
  return p.state==='ready'?`解析完成 · ${ok}/${p.total} 个有效${ok<p.total?'，请查看失败原因':''}`:`后台解析中 · ${p.entries.length}/${p.total}（其余等待处理）`;
}
function renderPreviewJobs(){
  const jobs=model.previewJobs;
  $('previewJobs').hidden=!jobs.length;
  const loading=jobs.filter(j=>!j.expired&&j.data?.state!=='ready').length;
  const ready=jobs.filter(j=>!j.expired&&j.data?.state==='ready').length;
  $('previewJobsSummary').textContent=`后台解析 · ${loading} 批处理中 · ${ready} 批待查看`;
  $('previewReturn').hidden=model.route==='download'||!jobs.length;
  $('previewReturn').textContent=`解析 ${jobs.length} 批`;
  for(const el of [...$('previewJobList').children])if(!jobs.some(j=>j.id===el.dataset.job))el.remove();
  for(const job of jobs){
    let el=$('previewJobList').querySelector(`[data-job="${job.id}"]`);
    if(!el){el=document.createElement('article');el.className='preview-job';el.dataset.job=job.id;
      el.innerHTML='<div><b class="preview-job-title"></b><p class="help preview-job-state"></p></div><div class="button-row"><button type="button" class="secondary" data-preview-open></button><button type="button" class="text-button" data-preview-dismiss>移除记录</button></div>';
      $('previewJobList').prepend(el);
    }
    el.querySelector('.preview-job-title').textContent=job.data?.entries.find(x=>x.status==='ok')?.title||job.draft.sentText.split(/\r?\n/)[0];
    el.querySelector('.preview-job-state').textContent=previewJobText(job);
    const open=el.querySelector('[data-preview-open]');open.textContent=job.expired?'重新填写链接':job.data?.state==='ready'?'查看结果':'查看进度';open.disabled=model.previewSubmitting;
    el.querySelector('[data-preview-dismiss]').hidden=!job.expired&&job.data?.state!=='ready';
    el.querySelector('[data-preview-dismiss]').disabled=model.previewSubmitting;
  }
}
function rememberPreviewChoices(){
  const job=model.previewJobs.find(j=>j.id===model.previewActive);if(!job)return;
  for(const box of $('previewEntries').querySelectorAll('.preview-select'))job.choices[box.dataset.index]={selected:box.checked,pages:[...box.closest('article').querySelectorAll('.preview-page:checked')].map(p=>Number(p.dataset.page))};
  savePreviewJobs();
}
function openPreviewJob(job){
  if(model.previewSubmitting)return;
  if(job.expired){$('urls').value=job.draft.sentText;renderResources('items',job.draft.items);$('allowLower').checked=job.draft.allow_lower;model.formTouched=true;countLinks();location.hash='download';return;}
  rememberPreviewChoices();model.previewActive=job.id;model.preview=job.data;model.previewDraft=job.draft;
  $('previewEntries').replaceChildren();$('confirmPreview').disabled=true;
  $('previewProgress').textContent=previewJobText(job);message('previewError',job.error);
  $('previewOptions').textContent='将保存：'+job.draft.items.map(k=>names[k]).join('、')+'；'+(job.draft.allow_lower?'允许低于最高画质':'最高画质优先');
  if(job.data)renderPreview(job.data);
  openDialog('previewDialog');
}
$('previewJobList').addEventListener('click',e=>{
  const el=e.target.closest('[data-job]'),job=model.previewJobs.find(j=>j.id===el?.dataset.job);if(!job||model.previewSubmitting)return;
  if(e.target.closest('[data-preview-open]'))openPreviewJob(job);
  if(e.target.closest('[data-preview-dismiss]')){model.previewJobs=model.previewJobs.filter(j=>j!==job);savePreviewJobs();renderPreviewJobs();}
});
let previewPolling=false;
async function pollPreviews(schedule=true){
  if(previewPolling){if(schedule)model.previewTimer=setTimeout(pollPreviews,2000);return;}
  previewPolling=true;const epoch=connection.epoch;
  try{if(!document.hidden&&connection.state==='online')await Promise.all(model.previewJobs.map(async job=>{
    if(job.expired)return;
    let checked=false;
    if(job.data?.state==='ready'&&Date.now()/1000>=job.data.expires_at)job.expired=true;
    if(!job.expired&&job.data?.state!=='ready')try{
      checked=true;
      job.data=await api('/api/previews/'+job.id);job.error='';
       if(epoch!==connection.epoch||!model.previewJobs.includes(job))return;
      if(job.data.state==='ready'&&!job.notified){job.notified=true;toast('后台解析完成，请在「后台解析」中查看结果');}
     }catch(error){if(error.superseded)return;job.error=error.message;if(error.status===410||error.status===404)job.expired=true;}
    if(model.previewActive===job.id&&$('previewDialog').open){
      if(job.expired){model.preview=null;$('previewProgress').textContent=previewJobText(job);$('confirmPreview').disabled=true;}
      else if(job.data)renderPreview(job.data);
      if(checked||job.expired)message('previewError',job.error,'error');
    }
  }));
  renderPreviewJobs();savePreviewJobs();
   }finally{previewPolling=false;if(schedule)model.previewTimer=setTimeout(pollPreviews,2000);}
}

function existingNotice(hit){
  const box=document.createElement('div');box.className='existing-download';
  const note=document.createElement('strong');note.textContent=`${['queued','running'].includes(hit.status)?'已有任务':'已下载'} · #${hit.id}${hit.pages?.length?' · '+hit.pages.map(n=>'P'+n).join('、'):''}`;
  const path=document.createElement('small');path.textContent=hit.path||'等待任务生成文件';
  const locate=document.createElement('button');locate.type='button';locate.className='secondary';locate.textContent='定位已有任务';
  locate.onclick=e=>{e.preventDefault();locateTask(hit.id);};box.append(note,path,locate);
  if(hit.extra_items?.length){const more=document.createElement('small');more.textContent='未另行下载：'+hit.extra_items.map(k=>names[k]||k).join('、');box.append(more);}
  return box;
}
async function lookupExisting(container,key,entries,selector,collectionRow=false){
  entries=entries.filter(e=>e.selectable!==false&&e.url);
  const first=entries[0]&&container.querySelector(selector(entries[0]));
  if(!first||first.dataset.lookup===key)return;first.dataset.lookup=key;
  try{
    const {duplicates}=await api('/api/tasks/existing',{entries:entries.map(e=>({id:e.id,url:e.url,pages:Array.isArray(e.pages)?e.pages.map(p=>p.page):null}))});
    if(!first.isConnected||!container.contains(first))return;
    for(const hit of duplicates){const row=container.querySelector(selector(entries[hit.index]));if(!row)continue;
      if(collectionRow)row.closest('label').after(existingNotice(hit));else row.append(existingNotice(hit));}
  }catch{delete first.dataset.lookup;} // Confirmation checks again even if this advisory lookup failed.
}
function showSubmission(r){
  const n=(r.created_ids||r.ids).length,hits=r.duplicates||[];
  message('downloadSuccess',`已新增 ${n} 个任务。${hits.length?'已有视频见下方。':''}`,'success');
  for(const hit of hits)$('downloadSuccess').append(existingNotice(hit));
  if(n){const a=document.createElement('a');a.href='#tasks';a.textContent='查看任务 →';$('downloadSuccess').append(a);}
  toast(hits.length&&!n?'已有任务，无需重复下载':`已新增 ${n} 个任务`);
}
async function locateTask(id){
  for(const dialog of document.querySelectorAll('dialog[open]'))dialog.close();
  clearTimeout(model.searchTimer);model.locatedTask=Number(id);model.filter='all';model.anchor=null;model.page=1;
  $('taskSearch').value='#'+id;
  $('taskFilters').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.filter==='all')));
  location.hash='tasks';applyRoute('tasks');await refreshTasks();refreshQueues();
  // Force a highlight even if polling already rendered the same exact-ID search.
  renderTasks(true);const card=$('taskList').querySelector(`[data-id="${Number(id)}"]`)?.closest('article');
  if(card){card.focus({preventScroll:true});card.scrollIntoView({block:'center'});}
  else toast('未找到该任务，记录可能已移除；可重新提交检查',true);
}
function duration(sec){if(sec==null||!Number.isFinite(Number(sec)))return '时长未知';sec=Math.round(Number(sec));return `${Math.floor(sec/3600)?Math.floor(sec/3600)+':':''}${String(Math.floor(sec%3600/60)).padStart(2,'0')}:${String(sec%60).padStart(2,'0')}`;}
function subtitleLabel(s){return s?.label||({available:'有可选字幕',none:'本次未查到字幕',unknown:'字幕待查询',login_required:'字幕需登录'}[s?.state]||'字幕状态未记录');}
function codecLabel(codec){const c=String(codec||'');return /^(avc|h264)/i.test(c)?'H.264':/^(hev|hvc|hevc|dvh)/i.test(c)?'HEVC':/^(av01|av1)/i.test(c)?'AV1':/^(vp09|vp9)/i.test(c)?'VP9':c;}
function renderPreview(p){
  model.preview=p;$('previewProgress').textContent=p.state==='ready'?`已完成解析，请核对内容后确认（${p.entries.filter(x=>x.status==='ok').length}/${p.total} 个有效）`:`正在解析 ${p.entries.length}/${p.total}…`;
  for(const x of p.entries){
    if($('previewEntries').querySelector(`[data-entry="${x.index}"]`))continue;
    const article=document.createElement('article');article.className='preview-entry';article.dataset.entry=x.index;
    if(x.status!=='ok'){article.innerHTML=`<p class="error">${esc(x.error)}</p><small>${esc(x.input)}</small>`;$('previewEntries').append(article);continue;}
    const q=x.quality,summary=q?`${q.width}×${q.height} · ${q.fps||'?'} fps · ${codecLabel(q.codec)}`:'画质暂未获取';
    article.innerHTML=`<div class="preview-heading"><label class="check-line"><input type="checkbox" class="preview-select" data-index="${x.index}" checked><b>${esc(x.title)}</b></label></div><div class="preview-body"><div class="preview-cover" data-cover></div><div><p>${esc(x.author)} · ${duration(x.duration)}</p><p class="help">${esc(x.site==='bili'?'Bilibili':'YouTube')} · ${esc(x.id)}</p><a href="${esc(x.url)}" target="_blank" rel="noopener">打开原视频核对 ↗</a><div class="info-badges"><span>${esc(summary)}</span><span>${esc(subtitleLabel(x.subtitles))}</span></div>${x.quality_page?`<p class="help">画质与字幕查询对应 P${x.quality_page}，其余分 P 在下载时分别解析。</p>`:''}<p class="help">${esc((x.subtitles?.tracks||[]).map(t=>t.name||t.language).join('、'))}</p></div></div>${(x.warnings||[]).map(w=>`<p class="inline-message error">${esc(w)}</p>`).join('')}<details class="advanced"><summary>简介与分 P 选择</summary><p class="preview-description">${esc(x.description||'无简介')}</p><div class="preview-pages">${x.pages.map(pg=>`<label class="check-line"><input type="checkbox" class="preview-page" data-page="${pg.page}" ${x.selected_pages.includes(pg.page)?'checked':''}>P${pg.page} · ${esc(pg.title)} <small>${duration(pg.duration)}</small></label>`).join('')}</div></details>`;
    const cover=article.querySelector('[data-cover]');cover.textContent='封面暂不可用';
    article.querySelector('.preview-body .help').textContent=(platformNames[x.site]||x.site)+' · '+x.id;
    const choice=model.previewJobs.find(j=>j.id===p.id)?.choices[x.index];
    if(choice){article.querySelector('.preview-select').checked=choice.selected;for(const box of article.querySelectorAll('.preview-page'))box.checked=choice.pages.includes(Number(box.dataset.page));}
    if(x.thumbnail){try{const u=new URL(x.thumbnail.startsWith('//')?'https:'+x.thumbnail:x.thumbnail);if(u.protocol==='https:'||u.protocol==='http:'){const img=document.createElement('img');img.src=u.href;img.alt='视频封面';img.loading='lazy';img.referrerPolicy='no-referrer';img.onload=()=>cover.replaceChildren(img);img.onerror=()=>{cover.textContent='封面加载失败，可打开原视频核对';};cover.append(img);}}catch{}}
    $('previewEntries').append(article);
  }
  if(p.state==='ready'&&model.previewDraft?.items?.includes('video')){
    const entries=p.entries.filter(e=>e.status==='ok');
    lookupExisting($('previewEntries'),p.id,entries,entry=>`[data-entry="${entry.index}"]`);
  }
  updatePreviewButton();
}
function updatePreviewButton(){if(model.previewSubmitting)return;const n=$('previewEntries').querySelectorAll('.preview-select:checked').length;$('confirmPreview').disabled=model.preview?.state!=='ready'||!n;$('confirmPreview').textContent=`确认下载 ${n} 个视频`;}
$('previewEntries').addEventListener('change',()=>{rememberPreviewChoices();updatePreviewButton();});
$('previewDialog').addEventListener('close',rememberPreviewChoices);
$('confirmPreview').addEventListener('click',async()=>{
  if(!model.preview||!model.previewDraft||model.previewSubmitting)return;
  const job=model.previewJobs.find(j=>j.id===model.preview.id);if(!job||job.expired)return;
  const selections=[...$('previewEntries').querySelectorAll('.preview-select:checked')].map(box=>({index:Number(box.dataset.index),pages:[...box.closest('article').querySelectorAll('.preview-page:checked')].map(p=>Number(p.dataset.page))}));
  model.previewSubmitting=true;renderPreviewJobs();
  await busy($('confirmPreview'),'正在加入队列…',async()=>{
    try{const r=await api('/api/tasks',{preview_id:job.id,selections,items:job.draft.items,allow_lower:job.draft.allow_lower});
      model.previewJobs=model.previewJobs.filter(j=>j!==job);savePreviewJobs();renderPreviewJobs();
      closeDialog('previewDialog');model.anchor=null;model.page=1;showSubmission(r);await refreshTasks();
    }catch(e){message('previewError',e.message,'error');toast(e.message,true);}
  });
  model.previewSubmitting=false;renderPreviewJobs();updatePreviewButton();
});

const collection={id:null,page:1,total:0,selectableTotal:0,state:'empty',entries:[],selected:new Set(),excluded:new Set(),all:false,
  allThrough:0,allCount:0,timer:null,searchTimer:null,generation:0,request:0,draft:null,submitting:false};
const resumeCollection=document.createElement('button');resumeCollection.type='button';resumeCollection.id='collectionResume';resumeCollection.className='secondary';resumeCollection.textContent='继续读取';resumeCollection.hidden=true;$('collectionStop').after(resumeCollection);
resumeCollection.addEventListener('click',async()=>{try{
  await api('/api/collections/'+collection.id+'/resume',{});await refreshCollection();
}catch(err){message('collectionError',err.message,'error');}});
$('openCollection').addEventListener('click',()=>{openDialog('collectionDialog');if(collection.id)refreshCollection();$('collectionUrl').focus();});
$('collectionForm').addEventListener('submit',async e=>{
  e.preventDefault();if($('loadCollection').disabled)return;const items=selectedResources('items');
  if(collection.submitting)return;
  if(!items.length){message('collectionError','请先在下载页选择保存内容','error');return;}
  const generation=++collection.generation;clearTimeout(collection.timer);
  if(collection.id&&collection.state==='loading')api('/api/collections/'+collection.id+'/cancel',{}).catch(()=>{});
  collection.id=null;collection.page=1;collection.selected.clear();collection.excluded.clear();collection.all=false;
  collection.draft={items:[...items],allow_lower:$('allowLower').checked};$('collectionSearch').value='';
  $('collectionEntries').replaceChildren();$('collectionTools').hidden=true;$('confirmCollection').disabled=true;message('collectionError','');
  $('collectionProgress').textContent='正在读取列表，仅获取视频信息…';
  await busy($('loadCollection'),'正在读取…',async()=>{
    try{const data=await api('/api/collections',{url:$('collectionUrl').value.trim()});
      if(generation!==collection.generation){api('/api/collections/'+data.id+'/cancel',{}).catch(()=>{});return;}
      collection.id=data.id;renderCollection(data);scheduleCollection();
    }catch(err){if(generation===collection.generation){message('collectionError',err.message,'error');$('collectionProgress').textContent='读取失败';}}
  });
});
function scheduleCollection(){clearTimeout(collection.timer);if(collection.state==='loading'&&$('collectionDialog').open)collection.timer=setTimeout(refreshCollection,1800);}
async function refreshCollection(){
  if(!collection.id||!$('collectionDialog').open)return;
  const id=collection.id,request=++collection.request;
  try{const data=await api(`/api/collections/${id}?page=${collection.page}&q=${encodeURIComponent($('collectionSearch').value.trim())}`);
    if(id!==collection.id||request!==collection.request)return;renderCollection(data);
   }catch(err){if(!err.superseded)message('collectionError',err.message,'error');}
  scheduleCollection();
}
function collectionChecked(index){return collection.all&&index<collection.allThrough?!collection.excluded.has(index):collection.selected.has(index);}
function updateCollectionSelection(){
  const n=collection.all?collection.allCount-collection.excluded.size+collection.selected.size:collection.selected.size;
  $('collectionSelection').textContent=`已选 ${n} / ${collection.total} 个视频 · 跨页保留选择 · 将保存：${(collection.draft?.items||[]).map(k=>names[k]).join('、')}`;
  $('confirmCollection').disabled=collection.submitting||!n||!['ready','partial'].includes(collection.state);
  $('confirmCollection').textContent=`确认下载 ${n} 个视频`;
}
function renderCollection(data){
  collection.state=data.state;collection.entries=data.entries;collection.total=data.total;collection.selectableTotal=data.selectable_total??data.total;collection.page=data.page;
  $('collectionTools').hidden=false;
  $('collectionProgress').textContent=(data.state==='loading'?'正在读取':data.state==='ready'?'读取完成':data.state==='partial'?'列表未完全读取':'读取失败')+` · 已列出 ${data.total}${data.source_total?' / '+data.source_total:''} 个视频`;
  message('collectionError',data.error||'','error');
  $('collectionStop').hidden=data.state!=='loading';$('collectionAll').disabled=data.state==='loading'||data.confirmed;
  resumeCollection.hidden=!['partial','failed'].includes(data.state)||data.confirmed;resumeCollection.disabled=collection.submitting;
  $('collectionSearch').disabled=collection.submitting;$('collectionNone').disabled=collection.submitting||data.confirmed;
  $('collectionPageSelect').disabled=collection.submitting||data.confirmed;$('collectionStop').disabled=collection.submitting;
  $('collectionPage').textContent=`第 ${data.page} / ${data.pages} 页 · 搜索匹配 ${data.matched} 条`;
  $('collectionPrev').disabled=data.page<=1;$('collectionNext').disabled=data.page>=data.pages;
  $('collectionEntries').innerHTML=data.entries.map(entry=>`<label class="collection-row"><input type="checkbox" data-collection-index="${entry.index}" ${entry.selectable===false?'disabled':collectionChecked(entry.index)?'checked':''}><span><b>${esc(entry.title)}</b><small>${esc(entry.author||platformNames[entry.site])} · ${duration(entry.duration)} · ${esc(entry.id)}${entry.unavailable_reason?' · '+esc(entry.unavailable_reason):''}</small></span></label>`).join('')||'<p class="help">暂无符合条件的视频。</p>';
  if(collection.draft?.items?.includes('video')&&data.state!=='loading')lookupExisting($('collectionEntries'),`${collection.id}:${data.page}`,data.entries,entry=>`[data-collection-index="${entry.index}"]`,true);
  updateCollectionSelection();
}
$('collectionEntries').addEventListener('change',e=>{
  if(!e.target.matches('[data-collection-index]'))return;const i=Number(e.target.dataset.collectionIndex);
  if(collection.all&&i<collection.allThrough){if(e.target.checked)collection.excluded.delete(i);else collection.excluded.add(i);}
  else{if(e.target.checked)collection.selected.add(i);else collection.selected.delete(i);}
  updateCollectionSelection();
});
function repaintCollectionChoices(){for(const input of $('collectionEntries').querySelectorAll('input'))input.checked=!input.disabled&&collectionChecked(Number(input.dataset.collectionIndex));updateCollectionSelection();}
$('collectionAll').addEventListener('click',()=>{collection.all=true;collection.allThrough=collection.total;collection.allCount=collection.selectableTotal;collection.selected.clear();collection.excluded.clear();repaintCollectionChoices();});
$('collectionNone').addEventListener('click',()=>{collection.all=false;collection.selected.clear();collection.excluded.clear();repaintCollectionChoices();});
$('collectionPageSelect').addEventListener('click',()=>{for(const e of collection.entries){if(e.selectable===false)continue;if(collection.all&&e.index<collection.allThrough)collection.excluded.delete(e.index);else collection.selected.add(e.index);}repaintCollectionChoices();});
$('collectionSearch').addEventListener('input',()=>{++collection.request;collection.page=1;clearTimeout(collection.searchTimer);collection.searchTimer=setTimeout(refreshCollection,250);});
for(const [id,delta] of [['collectionPrev',-1],['collectionNext',1]])$(id).addEventListener('click',()=>{collection.page+=delta;refreshCollection();});
$('collectionStop').addEventListener('click',async()=>{try{await api('/api/collections/'+collection.id+'/cancel',{});await refreshCollection();}catch(err){message('collectionError',err.message,'error');}});
$('confirmCollection').addEventListener('click',async()=>{
  if(!collection.id||!collection.draft||collection.submitting)return;
  collection.submitting=true;$('loadCollection').disabled=true;
  for(const el of $('collectionTools').querySelectorAll('input,button'))el.disabled=true;
  await busy($('confirmCollection'),'正在创建任务…',async()=>{
    try{const result=await api('/api/tasks',{collection_id:collection.id,collection_selection:{all:collection.all,
      through:collection.allThrough,indices:[...collection.selected],excluded:[...collection.excluded]},...collection.draft},60000);
      collection.state='submitted';closeDialog('collectionDialog');model.page=1;model.anchor=null;
      showSubmission(result);await refreshTasks();
    }catch(err){message('collectionError',err.message,'error');}
  });
  collection.submitting=false;$('loadCollection').disabled=false;
  if($('collectionDialog').open)await refreshCollection();
  updateCollectionSelection();
});
$('collectionDialog').addEventListener('close',()=>{++collection.generation;++collection.request;clearTimeout(collection.timer);
  if(collection.id&&collection.state==='loading'){api('/api/collections/'+collection.id+'/cancel',{}).catch(()=>{});collection.state='partial';}
});

function taskMatches(task){
  const q=$('taskSearch').value.trim().toLowerCase();
  if(q&&!`${task.title||''} ${task.url} ${task.bvid||''}`.toLowerCase().includes(q))return false;
  if(model.filter==='active')return activeStates.has(task.status);
  if(model.filter==='done')return task.status==='done';
  if(model.filter==='attention')return ['partial','failed'].includes(task.status);
  return true;
}
function formatTime(ts){return ts?new Date(ts*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'';}
function source(task){
  let site=Object.hasOwn(platformNames,task.platform)?task.platform:null;
  if(!site){try{const host=new URL(task.url).hostname.toLowerCase();site=/(^|\.)youtu(?:be\.com|\.be)$/.test(host)?'youtube':/(^|\.)(x\.com|twitter\.com)$/.test(host)?'twitter':/(^|\.)tiktok\.com$/.test(host)?'tiktok':/(^|\.)(douyin\.com|iesdouyin\.com)$/.test(host)?'douyin':'bili';}catch{site='bili';}}
  return site==='youtube'?'yt':site;
}
function recoveryLabel(t){return ({dispatched:'已发送排错工单',agent_finished:'诊断建议已返回',resolved:'已验证恢复',dispatch_failed:'排错发送失败',dispatch_interrupted:'排错已中断'}[t.hermes_state])||(t.recovery_state==='pending_hermes'?'故障工单已保存':'');}
function taskActions(t, action){
  if(t.status==='cancelling')return '<span class="help">正在取消…</span>';
  if(activeStates.has(t.status))return action('cancel','取消','text-button');
  const video=t.status==='done'&&((t.options?.items||[]).includes('video')||Object.entries(t.results||{}).some(([k,v])=>/^media/.test(k)&&v?.file));
  return (video?action('preview-video','预览')+action('download-video','下载视频'):'')+(['failed','partial','cancelled'].includes(t.status)?action('retry','重试'):'')+action('delete','移除','text-button');
}
function renderTasks(force=false){
  const list=model.tasks,meta=model.listing||{},counts=meta.counts||{},signature=JSON.stringify([list,model.filter,$('taskSearch').value]);
  $('taskCount').textContent=`共 ${meta.total||0} 条符合条件 · 全部 ${meta.all_total||0} 条记录`;
  const active=(counts.queued||0)+(counts.running||0)+(counts.cancelling||0);
  $('activeCount').textContent=active||'暂无';$('doneCount').textContent=counts.done||0;
  $('pageInfo').textContent=`第 ${meta.page||1} / ${meta.pages||1} 页`;
  $('prevPage').disabled=(meta.page||1)<=1;$('nextPage').disabled=(meta.page||1)>=(meta.pages||1);
  $('newTasks').hidden=!meta.new_count;$('newTasks').textContent=`有 ${meta.new_count||0} 条新任务，查看最新`;
  $('navCount').textContent=active;$('navCount').hidden=!active;
  $('recentTask').textContent=meta.newest?`最近：${meta.newest.title||meta.newest.url}`:'还没有下载任务';
  if(!force&&signature===model.taskSignature)return;
  model.taskSignature=signature;
  const focus=document.activeElement?.closest('#taskList button');
  const restore=focus?{id:focus.dataset.id,action:focus.dataset.action}:null;
  if(!list.length){
    $('taskList').innerHTML=`<div class="empty-state">${icon('tasks')}<h2>${meta.all_total?'没有符合条件的任务':'还没有下载任务'}</h2><p>${meta.all_total?'试试切换状态或搜索关键词。':'把想保存的视频链接放进来，服务器会替你继续下载。'}</p>${meta.all_total?'':'<a href="#download" class="primary button-link">创建第一个任务</a>'}</div>`;
    return;
  }
  $('taskList').innerHTML=list.map(t=>{
    const err=taskError(t),recovery=recoveryLabel(t);
    const progress=t.retry_at&&t.status==='queued'?`第 ${t.auto_retry_count} 轮自动重试 · 预计 ${formatTime(t.retry_at)}，等待不占下载名额`:t.progress||'', match=progress.match(/([\d.]+)\/([\d.]+)\s*MB/i);
    const pct=match&&Number(match[2])>0?Math.max(0,Math.min(100,100*Number(match[1])/Number(match[2]))):null;
    const st=taskStatus(t);
    const result=Object.values(t.results||{}).find(r=>r.width&&r.height);
    const subtitleResults=Object.entries(t.results||{}).filter(([k])=>k.startsWith('subtitle'));
    const subtitlePending=activeStates.has(t.status) &&
      (subtitleResults.some(([,v])=>v.status==='failed') || ['failed','partial'].includes(result?.subtitles?.state));
    const subtitleText=subtitlePending?'字幕处理中':result?.subtitles?subtitleLabel(result.subtitles):
      !(t.options?.items||[]).includes('subtitle')?'未选择下载字幕':
      subtitleResults.some(([,v])=>v.status==='failed')?'字幕获取失败':
      subtitleResults.some(([,v])=>v.status==='ok')?'外挂字幕（旧任务记录）':
      subtitleResults.length?'本次未获取到字幕':'字幕待处理';
    const quality=result?`${result.width}×${result.height}${result.fps?' · '+Number(result.fps).toFixed(2).replace(/\.00$/,'')+' fps':''} · ${codecLabel(result.codec)} · ${subtitleText}`:subtitleText;
    const action=(name,label,cls='secondary')=>`<button type="button" class="${cls}" data-id="${t.id}" data-action="${name}">${label}</button>`;
    const site=source(t),platform=site==='yt'?'youtube':site;
    return `<article class="task-card"><span class="platform-icon ${site}" role="img" aria-label="${platformNames[platform]}">${platformIcon(platform)}</span><div><h2 class="task-title">${esc(t.title||t.url)}</h2><div class="task-meta"><span class="badge ${esc(t.status)}">${esc(st)}</span><span>#${t.id}</span><span>${esc(formatTime(t.created))}</span>${quality?`<span>${esc(quality)}</span>`:''}</div>${progress?`<p class="task-note">${esc(progress)}</p>`:''}${t.status==='running'&&t.phase==='downloading'?`<div class="progress-track ${pct===null?'indeterminate':''}" ${pct!==null?`role="progressbar" aria-label="任务 ${t.id} 下载进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}"`:''}><div ${pct!==null?`style="width:${pct}%"`:''}></div></div>`:''}${err?`<p class="task-note error compact-error">${esc(err)}</p>`:''}${recovery?`<p class="task-note">${esc(recovery)} · 在详情中查看结果</p>`:''}</div><div class="task-actions">${taskActions(t,action)}${action('detail','详情 / 文件','text-button')}</div></article>`;
  }).join('');
  const located=model.locatedTask&&$('taskList').querySelector(`[data-id="${model.locatedTask}"]`)?.closest('article');
  if(located){located.classList.add('located-task');located.tabIndex=-1;}
  if(restore)$('taskList').querySelector(`[data-id="${restore.id}"][data-action="${restore.action}"]`)?.focus({preventScroll:true});
}
$('taskFilters').addEventListener('click',e=>{
  const b=e.target.closest('[data-filter]');if(!b)return;model.filter=b.dataset.filter;
  $('taskFilters').querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));resetTaskPage();
});
$('taskSearch').addEventListener('input',()=>{++model.taskRequest;clearTimeout(model.searchTimer);model.searchTimer=setTimeout(resetTaskPage,250);});
function resetTaskPage(){model.locatedTask=null;model.page=1;model.anchor=null;refreshTasks();}
$('pageSize').addEventListener('change',()=>{model.pageSize=Number($('pageSize').value);resetTaskPage();});
$('newTasks').addEventListener('click',resetTaskPage);
$('cleanupForm').addEventListener('submit',async e=>{
  e.preventDefault();const days=Number($('cleanupDays').value);
  if(!Number.isInteger(days)||days<1||days>36500){toast('请输入1到36500之间的整数天数',true);return;}
  await busy($('cleanupTasks'),'检查记录…',async()=>{try{
    const preview=await api('/api/tasks/cleanup/preview',{days});
    if(!preview.count){toast('没有符合条件的已结束记录');return;}
    const before=new Date(preview.cutoff*1000).toLocaleString('zh-CN');
    if(!await confirmAction('清理旧任务记录？',`将清理全部历史中 ${before} 以前结束的 ${preview.count} 条记录，视频、字幕等所有下载文件均保留。进行中和排队任务不受影响。`,`清理 ${preview.count} 条记录`))return;
    const result=await api('/api/tasks/cleanup',{days,cutoff:preview.cutoff,anchor:preview.anchor});
    if(model.detail){closeDialog('taskDialog');model.detail=null;}
    model.taskSignature='';model.page=1;model.anchor=null;
    toast(`已清理 ${result.count} 条记录，下载文件全部保留`);await refreshTasks();
  }catch(err){toast(err.message,true);}});
});
for(const [id,delta] of [['prevPage',-1],['nextPage',1]])$(id).addEventListener('click',()=>{model.page+=delta;refreshTasks();$('tasksHeading').scrollIntoView({block:'start'});});
$('taskList').addEventListener('click',async e=>{
  const b=e.target.closest('[data-action]');if(!b)return;
  const id=Number(b.dataset.id),action=b.dataset.action;
  if(action==='preview-video')return;
  if(action==='download-video'){
    await busy(b,'读取视频…',async()=>{try{
      const result=await api(`/api/tasks/${id}/videos`),files=result.files||[];
      if(!files.length){toast('没有找到可下载的成品视频，请在详情中检查文件是否仍在服务器上',true);return;}
      if(files.length===1){
        const link=document.createElement('a');link.href=fileDownloadUrl(files[0]);link.download='';document.body.append(link);link.click();link.remove();
      }else{$('videoDownloads').innerHTML=files.map(fileRow).join('');openDialog('videoDownloadDialog');}
    }catch(err){toast(err.message,true);}});return;
  }
  if(action==='detail'){await openTaskDetail(id);return;}
  let options={};
  if(action==='delete'){
    options=await confirmAction('移除任务记录？','是否同时删除这个任务已下载的文件？不勾选则保留服务器上的文件。','仅移除记录',{fileChoice:true});
    if(!options)return;
  }
  await busy(b,'处理中…',async()=>{try{
    const result=await api(`/api/tasks/${id}/${action}`,options);
    toast(action==='delete'?(result.files_deleted?'任务记录及下载文件已删除':'任务记录已移除，下载文件已保留'):{cancel:'已请求取消',retry:'已重新加入队列'}[action]);
    model.taskSignature='';await refreshTasks();
  }catch(err){toast(err.message,true);}});
});
async function refreshTasks(timeout=25000){
  const request=++model.taskRequest;model.refreshing=true;
  const params=new URLSearchParams({paged:'1',page:model.page,size:model.pageSize,state:model.filter,q:$('taskSearch').value.trim()});
  if(model.anchor!==null)params.set('anchor',model.anchor);
   try{const result=await api('/api/tasks?'+params,undefined,timeout);if(request!==model.taskRequest)return false;
    if(!Array.isArray(result.items))throw Error('当前服务尚未支持历史任务分页，请升级服务');
      model.tasks=result.items;model.listing=result;model.page=result.page;model.anchor=result.anchor;
     renderTasks();message('taskError','');$('updatedAt').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN');return true;}
   catch(e){if(request!==model.taskRequest||e.superseded)return false;message('taskError',e.message);if(!model.taskSignature)$('taskList').innerHTML='<div class="empty-state"><h2>暂时无法读取任务</h2><p>已保留当前筛选，可以点页面上方「立即重连」。</p></div>';return false;}
  finally{if(request===model.taskRequest)model.refreshing=false;}
}
function bytes(n){return n>=2**30?(n/2**30).toFixed(2)+' GB':n>=2**20?(n/2**20).toFixed(2)+' MB':(n/1024).toFixed(1)+' KB';}
function resourceLabel(key){const base=key.replace(/P\d+$/,'');return (base==='media'?'视频 / 音频':names[base]||key)+(key.match(/P\d+$/)?.[0]?' · '+key.match(/P\d+$/)[0]:'');}
async function openTaskDetail(id){
  model.detail=id;model.detailSignature='';model.fileLimit=50;$('fileSearch').value='';$('detailTitle').textContent='正在读取任务…';$('detailFiles').replaceChildren();$('detailResults').replaceChildren();message('detailError','');if($('detailRecovery'))message('detailRecovery','');
  $('taskDialog').dispatchEvent(new Event('task-details-reset'));openDialog('taskDialog');await refreshDetail();
}
async function refreshDetail(){
  const id=model.detail;if(!id||!$('taskDialog').open)return;
  try{
    const t=await api('/api/tasks/'+id);if(model.detail!==id||!$('taskDialog').open)return;
    const signature=JSON.stringify(t);if(signature===model.detailSignature)return;model.detailSignature=signature;
    $('detailTitle').textContent=t.title||t.url;$('detailStatus').textContent=`#${id} · ${taskStatus(t)}${t.phase_label?' · '+t.phase_label:''}`;
    const receipt=t.hermes_receipt;
    const recovery=receipt?({dispatched:'工单已发送，等待外部处理结果',resolved:'下载服务确认已恢复',agent_finished:'已返回诊断建议，尚未确认下载完成',dispatch_failed:'排错接口发送失败',dispatch_interrupted:'排错已中断',cancelled:'任务已取消，工单已关闭',superseded:'工单已被手动重试替代'}[receipt.state]||'故障工单已记录'):t.recovery_state==='pending_hermes'?'故障工单已保存在本地；可在设置中启用机器人或大模型诊断':'';
    if(!$('detailRecovery')){const p=document.createElement('p');p.id='detailRecovery';p.className='inline-message';p.hidden=true;$('detailError').after(p);}
    message('detailRecovery',recovery+(receipt?.summary?'\n'+receipt.summary:''));
    if(!$('resendSupport')){const b=document.createElement('button');b.id='resendSupport';b.type='button';b.className='secondary';b.textContent='重新发送诊断工单';$('detailRecovery').after(b);}
    $('resendSupport').hidden=!t.recovery_id||!['failed','partial'].includes(t.status);
    $('resendSupport').onclick=async()=>{try{await api('/api/repairs/'+t.recovery_id+'/send',{});toast('工单已加入后台诊断队列');}catch(e){toast(e.message,true);}};
    message('detailError',taskError(t),'error');
    $('detailPath').value=t.folder||'任务尚未生成目录';$('copyPath').disabled=!t.folder;
    $('detailResults').innerHTML=Object.entries(t.results||{}).map(([k,v])=>{
      const display=resourcePresentation(t,v);
      const pending=activeStates.has(t.status)&&v.status==='failed';
      return `<div class="result-item ${display.failed?'failed':''}"><b>${esc(resourceLabel(k))}</b> · ${esc(display.label)}${display.note?`<p>${esc(display.note)}</p>`:''}${!pending&&v.width?`<p>${esc(v.width)}×${esc(v.height)} · ${esc(v.fps||'帧率未记录')} fps · ${esc(codecLabel(v.codec))}</p>`:''}${!pending&&v.subtitles?`<p>${esc(subtitleLabel(v.subtitles))} · 内嵌字幕 ${esc(v.embedded_subtitles??'未记录')}</p>`:''}</div>`;
    }).join('');
    model.detailFiles=t.files||[];renderDetailFiles();
    $('taskDialog').dispatchEvent(new CustomEvent('task-details-update',{detail:t}));
    const logs=$('detailLogs'), atEnd=logs.scrollHeight-logs.scrollTop-logs.clientHeight<40;
    logs.textContent=(t.logs||[]).map(l=>`${formatTime(l.ts)}  ${l.msg}`).join('\n')||'暂无日志';if(atEnd)logs.scrollTop=logs.scrollHeight;
   }catch(e){if(!e.superseded&&model.detail===id){model.detailSignature='';message('detailError',e.message,'error');}}
}
$('taskDialog').addEventListener('close',()=>{model.detail=null;});
function renderDetailFiles(){
  const query=$('fileSearch').value.trim().toLowerCase(),files=model.detailFiles.filter(f=>`${f.name} ${f.label||''}`.toLowerCase().includes(query));
  $('detailFiles').innerHTML=files.slice(0,model.fileLimit).map(fileRow).join('')||`<p class="help">${query?'没有符合条件的文件':'还没有可取回的文件。资源完成后会出现在这里。'}</p>`;
  $('fileCount').textContent=`显示 ${Math.min(model.fileLimit,files.length)} / ${files.length} 个文件`;
  $('moreFiles').hidden=files.length<=model.fileLimit;
}
function fileDownloadUrl(f){return '/files?dl=1&p='+encodeURIComponent(f.path);}
function fileRow(f){
  return `<div class="file-row"><span>${icon(f.kind==='comment'?'comment':f.kind==='cover'?'layers':f.kind==='video'?'download':'layers')}</span><div><span class="file-kind">${esc(f.label||'其他文件')}</span><a class="file-name" href="/files?p=${encodeURIComponent(f.path)}" target="_blank" rel="noopener">${esc(f.name)}</a><small>${bytes(f.size)}${f.media?' · '+esc(`${f.media.width}×${f.media.height} · ${f.media.fps||'?'} fps · ${f.media.codec_name} · ${subtitleLabel(f.media.subtitles)}`):''}</small></div><a class="button-link secondary" href="${fileDownloadUrl(f)}" download>下载</a></div>`;
}
const fileControls=document.createElement('div');fileControls.className='list-controls';
fileControls.innerHTML='<label class="sr-only" for="fileSearch">搜索文件名或内容类型</label><input id="fileSearch" type="search" placeholder="搜索文件名或类型，如封面、评论"><small id="fileCount"></small>';
$('detailFiles').before(fileControls);
const moreFiles=document.createElement('button');moreFiles.id='moreFiles';moreFiles.type='button';moreFiles.className='secondary';moreFiles.textContent='再显示 50 个文件';moreFiles.hidden=true;$('detailFiles').after(moreFiles);
$('fileSearch').addEventListener('input',()=>{model.fileLimit=50;renderDetailFiles();});
moreFiles.addEventListener('click',()=>{model.fileLimit+=50;renderDetailFiles();});
$('copyPath').addEventListener('click',async()=>{
  try{if(!navigator.clipboard)throw Error();await navigator.clipboard.writeText($('detailPath').value);toast('路径已复制');}
  catch{$('detailPath').focus();$('detailPath').select();toast('已选中路径，可长按或按 Ctrl+C 复制');}
});

async function refreshStatus(timeout=45000){
  if(model.statusBusy)return;model.statusBusy=true;const request=++model.statusRequest;
  try{
    const s=await api('/api/status',undefined,timeout),a=s.bili||{};
    if(request!==model.statusRequest)return;
    const bs=a.login?`${a.name||'已登录'} · ${a.vip?'大会员有效':'普通账号 / 大会员未生效'}`:'未登录';
    $('account').textContent=bs;$('biliSummary').textContent=bs;$('biliLogout').disabled=!a.login;
    const ys=s.youtube?(s.youtube.cookies?'已保存 Cookie · 下载时验证':'游客模式 · 无 Cookie'):'未启用 YouTube';
    $('ytacct').textContent=ys;$('youtubeSummary').textContent=ys;$('uploadCookie').disabled=!s.youtube;$('deleteCookie').disabled=!s.youtube?.cookies;
    $('kernelVersion').textContent=s.kernel?.running||'未启用';
    $('kernelState').textContent=s.kernel?.pending_restart?'新版本已就绪，任务间隙生效':s.kernel?.latest_checked?`最近检查：${s.kernel.latest_checked}`:s.kernel?'等待检查':'未启用';
    $('ninjaState').textContent='网络代理：'+(!s.ninja?'直连（可在设置中填写代理地址）':s.ninja.error||(!s.ninja.auto?'已配置固定代理':s.ninja.running?'Ninja 运行中':'Ninja 按需启动'));
    if(s.ninja?.selection?.enabled){const n=s.ninja.selection;$('ninjaState').textContent+=' · '+(n.node?n.node+' · ':'')+(n.message||'自动评估节点')+(n.bps?' · 参考 '+(n.bps/1048576).toFixed(2)+' MB/s':'');}
    for(const site of ['twitter','tiktok','douyin']){
      const account=s.platforms?.[site],text=account?(account.cookies?'已保存 Cookie · 下载时验证':'公开内容模式 · 试用'):'服务尚未接入此平台';
      $('socialStatus-'+site).textContent=text;$(site+'Summary').textContent=text;
      const upload=$('socialAccounts').querySelector(`[data-cookie-upload="${site}"]`),del=$('socialAccounts').querySelector(`[data-cookie-delete="${site}"]`);
      upload.disabled=!account;del.disabled=!account?.cookies;
    }
    $('checkKernel').disabled=!s.kernel;
     const alerts=Object.entries(s.events||{}).filter(([key])=>!key.startsWith('repair:'));
     $('alerts').innerHTML=alerts.map(([,e])=>`<p class="task-note">${esc(e.msg)}</p>`).join('')||'<p class="help">暂无服务提醒</p>';
     $('alertSummary').textContent=alerts.length?`服务提醒 · ${alerts.length} 条`:'服务提醒 · 无';
    if(s.ui_version)$('versionLabel').textContent=`界面 ${UI_REVISION} · 服务 ${s.ui_version}`;
    $('appVersion').textContent=`应用版本 ${s.version||s.ui_version||'未知'} · ${s.release_name||'视频资料下载'}`;
    if(s.recovery){$('hermesState').textContent=s.recovery.error||s.recovery.agent_delivery||'本地故障日志';}
  }catch(e){if(e.superseded||request!==model.statusRequest)return;$('account').textContent='账号状态暂不可用';$('ytacct').textContent='账号状态暂不可用';for(const id of ['biliSummary','youtubeSummary',...['twitter','tiktok','douyin'].flatMap(site=>[site+'Summary','socialStatus-'+site])])$(id).textContent='暂无法检查';$('ninjaState').textContent=e.message;}
  finally{if(request===model.statusRequest)model.statusBusy=false;}
}
async function generateQr(){
  clearTimeout(model.qrTimer);const generation=++model.qrGeneration;
  $('qrImage').replaceChildren();$('qrMessage').textContent='正在生成二维码…';$('refreshQr').disabled=true;
  try{
    const q=await api('/api/login/qr');if(generation!==model.qrGeneration||!$('qrDialog').open)return;
    if(!q.png?.startsWith('data:image/png;base64,'))throw Error('服务仍在使用旧二维码接口，请更新服务');
    const img=document.createElement('img');img.alt='Bilibili 登录二维码';img.src=q.png;$('qrImage').replaceChildren(img);
    $('qrMessage').textContent='请在 Bilibili App 扫码并确认';const expires=Date.now()+180000;
    const poll=async()=>{
      if(generation!==model.qrGeneration||!$('qrDialog').open)return;
      if(Date.now()>expires){$('qrMessage').textContent='二维码已过期，请刷新后重试';return;}
      try{
        const p=await api('/api/login/poll');if(generation!==model.qrGeneration||!$('qrDialog').open)return;
        $('qrMessage').textContent=p.msg||'等待扫码';
        if(p.status==='ok'){toast('Bilibili 登录成功');$('qrImage').replaceChildren();await refreshStatus();return;}
        if(['expired','none'].includes(p.status)){$('qrMessage').textContent='二维码已过期或已刷新，请重新生成';return;}
      }catch(e){$('qrMessage').textContent=e.message+'；稍后自动重试';}
      if(generation===model.qrGeneration&&$('qrDialog').open)model.qrTimer=setTimeout(poll,3000);
    };
    model.qrTimer=setTimeout(poll,3000);
  }catch(e){$('qrMessage').textContent=e.message;}finally{if(generation===model.qrGeneration)$('refreshQr').disabled=false;}
}
$('biliLogin').addEventListener('click',()=>{openDialog('qrDialog');generateQr();});
$('refreshQr').addEventListener('click',generateQr);
$('qrDialog').addEventListener('close',()=>{++model.qrGeneration;clearTimeout(model.qrTimer);$('qrImage').replaceChildren();});
$('biliLogout').addEventListener('click',async()=>{
  if(!await confirmAction('退出 Bilibili？','之后的下载将以未登录状态获取资源。','退出登录'))return;
  await busy($('biliLogout'),'退出中…',async()=>{try{await api('/api/logout',{});toast('已退出 Bilibili');}catch(e){toast(e.message,true);}});refreshStatus();
});
$('uploadCookie').addEventListener('click',()=>$('ytfile').click());
$('ytfile').addEventListener('change',async e=>{
  const f=e.target.files[0];e.target.value='';if(!f)return;
  if(f.size>2000000){message('cookieMessage','文件超过 2 MB，请仅导出 youtube.com 的 Cookie','error');return;}
  await busy($('uploadCookie'),'正在保存…',async()=>{
    try{await api('/api/youtube/cookies',{text:await f.text()});message('cookieMessage','Cookie 已保存，下载时验证有效性。','success');}
    catch(err){message('cookieMessage',err.message,'error');}
  });refreshStatus();
});
$('deleteCookie').addEventListener('click',async()=>{
  if(!await confirmAction('移除 YouTube Cookie？','移除后将以游客模式下载，可随时重新上传。','移除'))return;
  try{await api('/api/youtube/logout',{});message('cookieMessage','已移除 Cookie','success');refreshStatus();}catch(e){message('cookieMessage',e.message,'error');}
});
$('checkKernel').addEventListener('click',async()=>{
  await busy($('checkKernel'),'正在发起检查…',async()=>{try{await api('/api/kernel/check',{});message('kernelMessage','已发起后台检查，可稍后刷新查看结果。','success');setTimeout(refreshStatus,12000);}catch(e){message('kernelMessage',e.message,'error');}});
});

$('socialAccounts').innerHTML=['twitter','tiktok','douyin'].map(site=>`<article class="card" data-account-platform="${site}"><div class="account-title"><span class="platform-icon ${site}" aria-hidden="true">${platformIcon(site)}</span><div><h2>${platformNames[site]}</h2><span class="help">试用接入 · 单条公开视频</span></div></div><p id="socialStatus-${site}" class="account-status">正在读取…</p><p class="help">${site==='douyin'?'通常需要近期导出的 douyin.com Cookie；遇到验证需在浏览器完成。':'支持单条公开视频；网络或登录限制可能导致解析失败。'} Cookie 只在本地上传，按平台隔离保存。</p><div class="button-row"><button type="button" class="secondary" data-cookie-upload="${site}">上传 cookies.txt</button><button type="button" class="secondary" data-cookie-delete="${site}">移除 Cookie</button><input type="file" id="cookie-${site}" data-cookie-file="${site}" accept=".txt" hidden></div><p id="cookieMessage-${site}" class="inline-message" role="status" hidden></p></article>`).join('');
$('socialAccounts').addEventListener('click',async e=>{
  const upload=e.target.closest('[data-cookie-upload]');if(upload){$('cookie-'+upload.dataset.cookieUpload).click();return;}
  const del=e.target.closest('[data-cookie-delete]');if(!del)return;const site=del.dataset.cookieDelete;
  if(!await confirmAction('移除 '+platformNames[site]+' Cookie？','移除后将尝试公开内容。','移除'))return;
  await busy(del,'移除中…',async()=>{try{await api('/api/platforms/'+site+'/logout',{});message('cookieMessage-'+site,'已移除 Cookie');refreshStatus();}catch(err){message('cookieMessage-'+site,err.message,'error');}});
});
$('socialAccounts').addEventListener('change',async e=>{
  const site=e.target.dataset.cookieFile,file=e.target.files?.[0];if(!site||!file)return;e.target.value='';
  if(file.size>2000000){message('cookieMessage-'+site,'文件超过 2 MB，请只导出本平台 Cookie','error');return;}
  const button=$('socialAccounts').querySelector(`[data-cookie-upload="${site}"]`);
  await busy(button,'正在保存…',async()=>{try{await api('/api/platforms/'+site+'/cookies',{text:await file.text()});message('cookieMessage-'+site,'已保存，下载时验证有效性。','success');refreshStatus();}catch(err){message('cookieMessage-'+site,err.message,'error');}});
});

// Add independent settings to the existing validated form.
const socialSettings=document.createElement('div');socialSettings.className='card setting-card';
socialSettings.innerHTML='<h2>新平台下载设置</h2><p class="help">三个平台独立排队，默认各 1 个下载；本地处理仍共用本地队列。</p>'+['twitter','tiktok','douyin'].map(site=>`<label class="field-label" for="concurrency_${site}">${platformNames[site]} 同时下载</label><select id="concurrency_${site}"><option value="1">1 个 · 默认</option><option value="2">2 个</option><option value="3">3 个</option><option value="4">4 个</option></select><label class="field-label" for="folder_${site}">${platformNames[site]} 文件夹规则</label><input id="folder_${site}" required spellcheck="false">`).join('');
$('settingsFields').append(socialSettings);
const proxySettings=document.createElement('article');proxySettings.className='card setting-card';
proxySettings.innerHTML='<h2>可选 Ninja 节点管理</h2><label class="check-line"><input type="checkbox" id="sProxyAuto">启用 Ninja 时自动评估国外媒体节点</label><p class="help">普通代理地址在本页下方「代理与外部排错」填写，无需管理器。此选项仅在配置 Ninja 管理 API 与 Token 后生效。</p>';
$('settingsFields').append(proxySettings);
const settingGroups=[
  {id:'storage',label:'存储与命名',description:'下载保存位置和文件夹规则',cards:['sDir','sFb']},
  {id:'downloads',label:'下载偏好',description:'默认内容、画质和任务并发',cards:['defaultItems','sCodec','sConcurrencyBili']},
  {id:'accounts',label:'平台与网络',description:'平台下载规则、评论与代理',cards:['sCl','concurrency_twitter','sProxyAuto']},
  {id:'playback',label:'播放与界面',description:'预览音量和页面主题',cards:['sPreviewVolume','themeChoices']},
  {id:'automation',label:'自动恢复',description:'失败重试和后台排查',cards:['sAutoRetries']},
];
const settingsPanels=document.createElement('div');settingsPanels.id='settingsPanels';settingsPanels.className='settings-panels';
for(const group of settingGroups){
  const panel=document.createElement('section');panel.className='settings-panel';panel.dataset.settingsPanel=group.id;panel.setAttribute('role','tabpanel');
  panel.setAttribute('aria-labelledby','settingsTab-'+group.id);
  const heading=document.createElement('div');heading.className='settings-panel-heading';
  heading.innerHTML=`<h2>${esc(group.label)}</h2><p>${esc(group.description)}</p>`;panel.append(heading);
  for(const id of group.cards){const card=$(id).closest('.setting-card')||$(id).closest('.card');if(card)panel.append(card);}
  settingsPanels.append(panel);
}
$('settingsFields').append(settingsPanels);
const settingsNav=$('settingsNav');
const mobileSettings=matchMedia('(max-width:760px)');
function updateSettingsOrientation(){settingsNav.setAttribute('aria-orientation',mobileSettings.matches?'horizontal':'vertical');}
updateSettingsOrientation();mobileSettings.addEventListener('change',updateSettingsOrientation);
settingsNav.innerHTML=settingGroups.map((group,index)=>`<button type="button" id="settingsTab-${group.id}" role="tab" aria-controls="panel-${group.id}" aria-selected="${index===0}" data-settings-tab="${group.id}"><span>${esc(group.label)}</span><small>${esc(group.description)}</small></button>`).join('');
for(const panel of settingsPanels.children)panel.id='panel-'+panel.dataset.settingsPanel;
function setSettingsTab(id,focus=false){
  if(!settingGroups.some(group=>group.id===id))id='storage';
  for(const tab of settingsNav.querySelectorAll('[role=tab]')){
    const selected=tab.dataset.settingsTab===id;tab.setAttribute('aria-selected',String(selected));tab.tabIndex=selected?0:-1;
    if(selected&&focus)tab.focus();
  }
  for(const panel of settingsPanels.children)panel.hidden=panel.dataset.settingsPanel!==id;
  const selectedTab=$('settingsTab-'+id);
  if(model.route==='settings'&&matchMedia('(max-width:760px)').matches){
    const navRect=settingsNav.getBoundingClientRect(),tabRect=selectedTab.getBoundingClientRect();
    if(tabRect.left<navRect.left||tabRect.right>navRect.right)settingsNav.scrollBy({left:tabRect.left-navRect.left-8,behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});
  }
  try{sessionStorage.setItem('ba-settings-tab',id);}catch{}
}
settingsNav.addEventListener('click',event=>{const tab=event.target.closest('[data-settings-tab]');if(tab)setSettingsTab(tab.dataset.settingsTab);});
settingsNav.addEventListener('keydown',event=>{
  if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key))return;
  const tabs=[...settingsNav.querySelectorAll('[role=tab]')],current=tabs.indexOf(document.activeElement);
  const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(current+(['ArrowRight','ArrowDown'].includes(event.key)?1:-1)+tabs.length)%tabs.length;
  event.preventDefault();setSettingsTab(tabs[next].dataset.settingsTab,true);
});
let savedSettingsTab='storage';try{savedSettingsTab=sessionStorage.getItem('ba-settings-tab')||'storage';}catch{}
setSettingsTab(savedSettingsTab);
$('settingsForm').noValidate=true;
document.querySelectorAll('[data-settings-shortcut]').forEach(link=>link.addEventListener('click',()=>setSettingsTab(link.dataset.settingsShortcut)));
document.querySelectorAll('[data-task-shortcut]').forEach(link=>link.addEventListener('click',()=>{
  model.filter=link.dataset.taskShortcut;
  $('taskFilters').querySelectorAll('[data-filter]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.filter===model.filter)));
  model.page=1;model.anchor=null;
}));

function setDirty(value=true){model.dirty=value;$('dirtyLabel').hidden=!value;$('saveState').textContent=value?'有未保存的修改':'设置已同步';if(value)$('saveMessage').textContent='修改仅在点击保存后生效';}
function fillSettings(s){
  if(!s)return;
  $('sProxyAuto').checked=s.proxy_auto_select!==false;
  $('sPreviewVolume').value=s.preview_volume??0;
  $('sPreviewVolumeValue').textContent=($('sPreviewVolume').value||0)+'%';
  const map={sDir:'download_dir',sFb:'folder_bili',sFy:'folder_youtube',sFree:'min_free_gb',sCodec:'codec',sHdr:'dynamic',sCl:'comment_limit',sRl:'reply_limit',sConcurrencyBili:'concurrency_bili',sConcurrencyYoutube:'concurrency_youtube',sConcurrencyLocal:'concurrency_local',sAutoRetries:'auto_retries'};
  for(const [id,k] of Object.entries(map))$(id).value=s[k];
  for(const site of ['twitter','tiktok','douyin'])for(const kind of ['concurrency','folder'])$(kind+'_'+site).value=s[kind+'_'+site]??(kind==='concurrency'?1:'{site}/{up}_{uid}/{title}_{id}');
  renderResources('defaultItems',s.items||Object.keys(names));
  $('currentDir').textContent=s.download_dir;
  $('vars').innerHTML=Object.entries(s.folder_vars||{}).map(([k,v])=>`<button type="button" data-variable="${esc(k)}" title="${esc(v)}">{${esc(k)}} · ${esc(v)}</button>`).join('');
  $('rootChips').replaceChildren();
  for(const path of s.roots||[]){const b=document.createElement('button');b.type='button';b.className='chip';b.textContent=path;b.addEventListener('click',()=>openFolder(path));$('rootChips').append(b);}
  $('diskInfo').textContent=s.disk?`剩余 ${s.disk.free_gb} GB / ${s.disk.total_gb} GB · 已用 ${s.disk.used_pct}%`:'目录磁盘信息暂不可用';
  $('diskFill').style.width=(s.disk?.used_pct||0)+'%';$('diskFill').classList.toggle('full',(s.disk?.used_pct||0)>85);
  if(!model.formTouched)renderResources('items',s.items||Object.keys(names));
  $('saveMessage').className='';$('saveMessage').textContent='保存后对新任务生效';
  setDirty(false);previewFolders();updateCodecHint();
}
async function loadSettings(){
  const request=++model.settingsRequest;
  if(!model.settings){$('settingsFields').disabled=true;$('saveSettings').disabled=true;}
  try{
    const settings=await api('/api/settings',undefined,8000);if(request!==model.settingsRequest)return false;
    if(!model.saving){model.settings=settings;if(!model.dirty)fillSettings(settings);}message('settingsLoadError','');
    if(!model.saving){$('settingsFields').disabled=false;$('saveSettings').disabled=false;}
    return true;
  }catch(e){
    if(e.superseded||request!==model.settingsRequest)return false;
    const text=e.status===404?'当前服务仍是旧版本，尚未提供设置接口。需要更新服务后才能修改默认目录。':e.message;
    message('settingsLoadError',text);if(!model.settings)$('currentDir').textContent='暂无法读取，请检查设置页';return false;
  }
}
$('settingsForm').addEventListener('input',()=>{if(!model.saving){setDirty();previewFolders();}});
$('settingsForm').addEventListener('change',()=>{if(!model.saving)setDirty();});
$('sPreviewVolume').addEventListener('input',()=>{$('sPreviewVolumeValue').textContent=$('sPreviewVolume').value+'%';});
function updateCodecHint(){const hints={auto:'自动：先选最高分辨率与帧率，再按现有流的兼容性选择编码。',avc:'H.264 优势：老设备、浏览器和剪辑软件支持广；相近观感下体积通常更大。',hev:'HEVC 优势：压缩效率较高，适合 4K 归档；播放设备需要支持 HEVC。',vp09:'VP9 优势：YouTube 高清流常见，现代浏览器支持较好；旧设备和剪辑软件兼容性较弱。',av01:'AV1 优势：压缩效率高，适合新设备与节省存储；旧设备软件解码可能卡顿。'};$('codecHint').textContent=hints[$('sCodec').value]||hints.auto;}
$('sCodec').addEventListener('change',updateCodecHint);
$('sFb').addEventListener('focus',()=>{model.lastRule='sFb';});$('sFy').addEventListener('focus',()=>{model.lastRule='sFy';});
$('vars').addEventListener('click',e=>{
  const b=e.target.closest('[data-variable]');if(!b)return;const input=$(model.lastRule),text='{'+b.dataset.variable+'}';
  const start=input.selectionStart??input.value.length,end=input.selectionEnd??start;
  input.value=input.value.slice(0,start)+text+input.value.slice(end);input.focus();input.setSelectionRange(start+text.length,start+text.length);setDirty();previewFolders();
});
function previewFolders(){
  const date=new Date().toLocaleDateString('sv-SE'),v={up:'示例作者',uid:'123456',title:'视频标题',id:'BV1xx411c7mD',pubdate:date,year:date.slice(0,4),month:date.slice(5,7),date,site:'B站'};
  for(const [input,output,values] of [['sFb','previewBili',v],['sFy','previewYoutube',{...v,up:'示例频道',uid:'UCxxxx',id:'aqz-KE-bpKQ',site:'YouTube'}]]){
    const path=$(input).value.replace(/\{(\w+)\}/g,(m,k)=>values[k]??m);$(output).textContent=$('sDir').value.replace(/\/$/,'')+'/'+path+'/video.mp4';
  }
}
$('restoreDir').addEventListener('click',()=>{$('sDir').value=model.settings.default_download_dir;setDirty();previewFolders();});
$('resetSettings').addEventListener('click',async()=>{
  if(model.dirty&&!await confirmAction('撤销未保存的修改？','恢复为服务器上最近一次保存的设置。','撤销修改'))return;
  fillSettings(model.settings);$('saveMessage').textContent='已恢复已保存的设置';
});
$('settingsForm').addEventListener('submit',async e=>{
  e.preventDefault();if(model.saving||!model.settings)return;
  const invalid=$('settingsFields').querySelector(':invalid');
  if(invalid){const panel=invalid.closest('[data-settings-panel]');if(panel)setSettingsTab(panel.dataset.settingsPanel);invalid.reportValidity();return;}
  const items=selectedResources('defaultItems');
  if(!items.length){setSettingsTab('downloads');$('saveMessage').textContent='默认下载内容至少选择一项';$('saveMessage').className='error';return;}
  const payload={download_dir:$('sDir').value,folder_bili:$('sFb').value,folder_youtube:$('sFy').value,items,
    codec:$('sCodec').value,dynamic:$('sHdr').value,comment_limit:Number($('sCl').value),reply_limit:Number($('sRl').value),min_free_gb:Number($('sFree').value),concurrency_bili:Number($('sConcurrencyBili').value),concurrency_youtube:Number($('sConcurrencyYoutube').value),concurrency_local:Number($('sConcurrencyLocal').value),auto_retries:Number($('sAutoRetries').value)};
  for(const site of ['twitter','tiktok','douyin']){payload['concurrency_'+site]=Number($('concurrency_'+site).value);payload['folder_'+site]=$('folder_'+site).value;}
  payload.proxy_auto_select=$('sProxyAuto').checked;
  payload.preview_volume=Number($('sPreviewVolume').value);
  ++model.settingsRequest;model.saving=true;$('settingsFields').disabled=true;$('resetSettings').disabled=true;
  await busy($('saveSettings'),'正在保存…',async()=>{
    try{const saved=await api('/api/settings',payload);++model.settingsRequest;model.settings=saved;fillSettings(saved);$('saveMessage').textContent='保存成功 · 下载设置用于新任务，预览音量用于下次打开';$('saveMessage').className='';toast('设置已保存');}
    catch(err){$('saveMessage').textContent=err.message;$('saveMessage').className='error';toast('设置未保存，请检查提示',true);}
  });
  model.saving=false;$('settingsFields').disabled=false;$('resetSettings').disabled=false;
});
async function browse(path){
  const seq=++model.browserSeq;$('directoryList').innerHTML='<p class="help">正在读取目录…</p>';$('chooseDir').disabled=true;message('browserError','');
  try{
    const r=await api('/api/dirs?path='+encodeURIComponent(path||''));if(seq!==model.browserSeq)return;
    model.browser=r;$('browserPath').textContent=r.path||'选择一个存储位置';$('browserDisk').textContent=r.disk?`剩余 ${r.disk.free_gb} GB`:'';
    $('parentDir').disabled=r.parent===null;$('chooseDir').disabled=!r.path;$('newFolderName').disabled=!r.path;
    $('directoryList').replaceChildren();
    for(const d of r.dirs){const b=document.createElement('button');b.type='button';b.innerHTML=icon('folder');const s=document.createElement('span');s.textContent=d;b.append(s);b.addEventListener('click',()=>browse(r.path?r.path.replace(/\/$/,'')+'/'+d:d));$('directoryList').append(b);}
    if(!r.dirs.length)$('directoryList').innerHTML='<p class="help">这是一个空文件夹，可以选择它或新建子文件夹。</p>';
  }catch(e){if(seq!==model.browserSeq)return;message('browserError',e.message,'error');$('directoryList').replaceChildren();model.browser=null;$('parentDir').disabled=true;}
}
function openFolder(path){openDialog('folderDialog');browse(path??$('sDir').value);}
$('browseDir').addEventListener('click',()=>openFolder());
$('allRoots').addEventListener('click',()=>browse(''));
$('parentDir').addEventListener('click',()=>browse(model.browser?.parent||''));
$('chooseDir').addEventListener('click',()=>{if(!model.browser?.path)return;$('sDir').value=model.browser.path;setDirty();previewFolders();closeDialog('folderDialog');toast('目录已选择，请点击「保存设置」生效');});
$('folderDialog').addEventListener('close',()=>{++model.browserSeq;});
$('newFolderForm').addEventListener('submit',async e=>{
  e.preventDefault();const parent=model.browser?.path,name=$('newFolderName').value.trim();if(!parent||!name)return;
  await busy(e.submitter,'创建中…',async()=>{try{await api('/api/dirs/create',{parent,name});$('newFolderName').value='';await browse(parent.replace(/\/$/,'')+'/'+name);}catch(err){message('browserError',err.message,'error');}});
});
async function reconnect(manual=false){
  if(connection.promise)return connection.promise;
  clearTimeout(connection.timer);connection.timer=null;connection.attempt++;connection.epoch++;
  for(const ctrl of connection.reads)ctrl.abort();
  ++model.taskRequest;++model.statusRequest;++model.settingsRequest;++model.queueRequest;
  model.refreshing=false;model.statusBusy=false;
  connection.state='connecting';
  connection.promise=(async()=>{
    try{
      // Probe the public service and authenticated API independently. A lost
      // Basic Auth session must not look like a network outage.
      try{await connectionProbe(8000);}
      catch(e){
        if(e.status===401){connection.state='auth';connection.detail='接口要求重新登录（HTTP 401）';clearTimeout(connection.timer);connection.timer=null;renderConnection();return false;}
        if(e.connectionStage==='auth'){connection.state='degraded';connection.detail=e.message;renderConnection();scheduleReconnect();return false;}
        connection.state=e.httpsTransportFailure?'https':'offline';connection.detail=e.httpsTransportFailure?'HTTPS 请求失败：'+e.message+'。可能与网络、服务入口或证书有关；证书需覆盖 '+location.hostname+'。':e.message;renderConnection();scheduleReconnect();return false;
      }
      if(connection.state!=='connecting')return false;
      connection.detail='';
       connection.state='online';connection.attempt=0;clearTimeout(connection.timer);connection.timer=null;
       window.dispatchEvent(new Event('bili-data-connected'));
      if(manual)toast('已重新连接，当前输入已保留');
      const updates=Promise.allSettled([refreshTasks(8000),loadSettings()]);
      refreshQueues();refreshDetail();refreshStatus(8000);pollPreviews(false);
      if($('collectionDialog').open)refreshCollection();
      if($('folderDialog').open)browse(model.browser?.path||$('sDir').value);
      await updates;return connection.state==='online';
    }finally{connection.promise=null;renderConnection();}
  })();
  renderConnection();return connection.promise;
}
$('refreshButton').addEventListener('click',()=>reconnect(true));
$('reconnectButton').addEventListener('click',()=>reconnect(true));
window.addEventListener('online',()=>reconnect());
window.addEventListener('offline',()=>connectionFailed('offline'));
renderResources('items',Object.keys(names));
restorePreviewJobs();pollPreviews();
applyRoute(['download','tasks','accounts','settings'].includes(location.hash.slice(1))?location.hash.slice(1):'download');
async function refreshQueues(){const request=++model.queueRequest;try{const s=await api('/api/queues');if(request!==model.queueRequest)return;const lanes=[...Object.entries(s.platforms).map(([key,q])=>[platformNames[key]||key,q]),['本地处理',s.local]];
  const busy=lanes.filter(([,q])=>q.active||q.waiting),preparing=(s.preparing?.active||0)+(s.preparing?.waiting||0),folder=s.waiting_folder||0;
  $('queueStats').innerHTML=busy.length?busy.map(([name,q])=>`<div><b>${esc(name)}</b><span>${q.active?`${q.active} / ${q.limit} ${name==='本地处理'?'处理中':'下载中'}`:'等待开始'}</span>${q.waiting?`<small>${q.waiting} 个等待</small>`:''}</div>`).join(''):`<p class="help queue-idle">${preparing?'正在准备 '+preparing+' 个任务':folder?'等待同目录任务完成':'暂无任务处理'}</p>`;
}catch(e){if(!e.superseded&&request===model.queueRequest)$('queueStats').innerHTML='<p class="help">队列状态暂不可用</p>';}}
async function pollTasks(){try{if(!document.hidden&&connection.state==='online'){if(!model.refreshing)await refreshTasks();await refreshDetail();if(model.route==='tasks')await refreshQueues();}}finally{setTimeout(pollTasks,4000);}}
reconnect();
setTimeout(pollTasks,4000);
async function pollStatus(){try{if(!document.hidden&&connection.state==='online')await refreshStatus();}finally{setTimeout(pollStatus,45000);}}
setTimeout(pollStatus,45000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)reconnect();});
