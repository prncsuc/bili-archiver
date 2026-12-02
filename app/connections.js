'use strict';
// Dedicated connection form, outside the ordinary preferences save transaction.
const integrationCard=document.createElement('article');
integrationCard.className='card setting-card';integrationCard.style.marginTop='24px';
integrationCard.innerHTML=`<div class="setting-heading"><div><h2>代理与外部排错</h2><p class="help">按需启用；不配置也能使用下载、日志和自动重试。设置立即保存。</p></div></div>
<form id="connectionsForm" autocomplete="off">
<label class="field-label" for="cProxy">代理地址</label><input id="cProxy" placeholder="http://127.0.0.1:7890 或 socks5h://127.0.0.1:1080" spellcheck="false">
<p id="cProxyState" class="help"></p><label class="check-line"><input id="cClearProxy" type="checkbox">清除已有代理，使用直连</label>
<label class="field-label" for="cMode">自动重试仍失败时</label><select id="cMode"><option value="off">只保留日志和工单</option><option value="webhook">发送到机器人 Webhook</option><option value="llm">大模型诊断建议</option><option value="file">文件工单（外部适配器）</option></select>
<div id="cWebhookFields"><label class="field-label" for="cWebhook">Webhook URL</label><input id="cWebhook" type="url" placeholder="https://bot.example.com/incidents"><label class="field-label" for="cToken">Webhook Bearer Token</label><input id="cToken" type="password" placeholder="留空保留已保存的 Token"><label class="check-line"><input id="cClearToken" type="checkbox">清除 Token</label></div>
<div id="cLlmFields"><label class="field-label" for="cBase">OpenAI 兼容 API Base URL</label><input id="cBase" type="url" placeholder="https://api.example.com/v1"><label class="field-label" for="cModel">模型名称</label><input id="cModel" placeholder="服务商提供的模型 ID" spellcheck="false"><label class="field-label" for="cKey">API Key</label><input id="cKey" type="password" placeholder="留空保留已保存的 Key"><label class="check-line"><input id="cClearKey" type="checkbox">清除 Key</label><p class="help">仅发送脱敏故障工单，返回诊断文字。不会执行模型命令，也不会把建议当作已修复。</p></div>
<p id="cSecrets" class="help"></p><div class="button-row"><button type="submit" id="cSave" class="primary">保存连接配置</button></div><p id="cMessage" class="inline-message" role="status" hidden></p></form>`;
$('settingsForm').after(integrationCard);
function connectionFields(){ $('cWebhookFields').hidden=$('cMode').value!=='webhook';$('cLlmFields').hidden=$('cMode').value!=='llm'; }
$('cMode').addEventListener('change',connectionFields);connectionFields();
async function loadConnections(){
  try{
    const c=await api('/api/connections');
    for(const [id,key] of [['cProxy','proxy_url'],['cMode','repair_mode'],['cWebhook','webhook_url'],['cBase','llm_base_url'],['cModel','llm_model']])$(id).value=c[key]||'';
    $('cProxyState').textContent=c.proxy_has_credentials?'已保存含认证信息的代理；地址留空会保留它。':c.proxy_configured?'已配置代理；国内平台默认直连，海外平台使用此地址。':'当前直连；Docker 中 127.0.0.1 指容器自身。';
    $('cSecrets').textContent=`机器人 Token：${c.webhook_token_configured?'已保存':'未配置'}；模型 Key：${c.llm_api_key_configured?'已保存':'未配置'}`;
    connectionFields();
  }catch(e){message('cMessage','连接配置读取失败：'+e.message,'error');}
}
$('connectionsForm').addEventListener('submit',async e=>{
  e.preventDefault();
  const c={repair_mode:$('cMode').value,webhook_url:$('cWebhook').value,llm_base_url:$('cBase').value,llm_model:$('cModel').value};
  if($('cClearProxy').checked)c.proxy_url='';else if($('cProxy').value.trim())c.proxy_url=$('cProxy').value.trim();
  if($('cClearKey').checked)c.llm_api_key='';else if($('cKey').value)c.llm_api_key=$('cKey').value;
  if($('cClearToken').checked)c.webhook_token='';else if($('cToken').value)c.webhook_token=$('cToken').value;
  await busy($('cSave'),'保存中…',async()=>{
    try{
      await api('/api/connections',c);$('cKey').value='';$('cToken').value='';
      for(const id of ['cClearProxy','cClearKey','cClearToken'])$(id).checked=false;
      message('cMessage','连接配置已保存，对后续解析和排错生效。','success');await loadConnections();
    }catch(error){message('cMessage',error.message,'error');}
  });
});
loadConnections();
