"""Optional integrations; credentials never appear in public configuration responses."""
import json
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

ENV = {'proxy_url':'BA_PROXY', 'repair_mode':'BA_REPAIR_MODE',
       'webhook_url':'BA_REPAIR_WEBHOOK', 'webhook_token':'BA_REPAIR_WEBHOOK_TOKEN',
       'llm_base_url':'BA_LLM_BASE_URL', 'llm_model':'BA_LLM_MODEL', 'llm_api_key':'BA_LLM_API_KEY'}
SECRETS = {'webhook_token', 'llm_api_key'}
DEFAULTS = {'proxy_url':'', 'repair_mode':'off', 'webhook_url':'', 'webhook_token':'',
            'llm_base_url':'', 'llm_model':'', 'llm_api_key':''}


def validate_url(value, proxy=False):
    if not value:
        return ''
    if not isinstance(value, str) or len(value)>2048:
        raise ValueError('地址格式不正确')
    u=urlsplit(value)
    schemes=('http','https','socks5','socks5h') if proxy else ('http','https')
    if u.scheme not in schemes or not u.hostname or u.fragment or (not proxy and (u.username or u.password)):
        raise ValueError('请输入有效的 '+('/'.join(schemes))+' 地址')
    try: u.port
    except ValueError: raise ValueError('端口不正确') from None
    return value.rstrip('/')


class Connections:
    def __init__(self, directory, env=None):
        env=os.environ if env is None else env
        self.path=Path(directory)/'connections.json'
        self.lock=threading.RLock()
        self.data={k:env.get(ENV[k],v) for k,v in DEFAULTS.items()}
        if self.path.is_file():
            saved=json.loads(self.path.read_text(encoding='utf-8'))
            self.data.update({k:v for k,v in saved.items() if k in DEFAULTS})

    def snapshot(self):
        with self.lock: return dict(self.data)

    def public(self):
        data=self.snapshot()
        result={k:v for k,v in data.items() if k not in SECRETS and k!='proxy_url'}
        # Proxy user/password are credentials too. Only expose a redacted label.
        u=urlsplit(data['proxy_url'])
        result['proxy_url']='' if u.username or u.password else data['proxy_url']
        result['proxy_configured']=bool(data['proxy_url'])
        result['proxy_has_credentials']=bool(u.username or u.password)
        result.update({k+'_configured':bool(data[k]) for k in SECRETS})
        return result

    def update(self, changes):
        if not isinstance(changes,dict) or set(changes)-set(DEFAULTS):
            raise ValueError('连接配置字段不正确')
        with self.lock:
            data=dict(self.data)
            for k,v in changes.items():
                if not isinstance(v,str) or len(v)>4096 or any(c in v for c in '\r\n\x00'):
                    raise ValueError('连接配置值不正确')
                data[k]=v.strip()
            if data['repair_mode'] not in ('off','webhook','llm','file'):
                raise ValueError('排错方式不正确')
            for k in ('proxy_url','webhook_url','llm_base_url'):
                data[k]=validate_url(data[k],k=='proxy_url')
            if data['repair_mode']=='webhook' and not data['webhook_url']:
                raise ValueError('请填写机器人 Webhook 地址')
            if data['repair_mode']=='llm' and not all(data[k] for k in ('llm_base_url','llm_model','llm_api_key')):
                raise ValueError('请填写模型 API 地址、模型名和 Key')
            self.path.parent.mkdir(parents=True,exist_ok=True)
            temp=self.path.with_suffix('.tmp')
            try:
                with temp.open('w',encoding='utf-8') as f:
                    os.chmod(temp,0o600)
                    json.dump(data,f,ensure_ascii=False,indent=2)
                    f.flush();os.fsync(f.fileno())
                temp.replace(self.path)
            finally:temp.unlink(missing_ok=True)
            self.data=data
            return self.public()
