"""urllib-compatible opener with HTTP and SOCKS proxy support via requests."""
import io
import urllib.error
import urllib.request


class SocksOpener:
    def __init__(self, proxy, cookiejar=None, allowed_hosts=None):
        import requests
        self.session=requests.Session();self.session.trust_env=False
        self.session.proxies={'http':proxy,'https':proxy}
        if cookiejar is not None:self.session.cookies=cookiejar
        self.allowed_hosts=allowed_hosts

    def open(self, request, timeout=30):
        from requests.exceptions import RequestException
        if isinstance(request,str):request=urllib.request.Request(request)
        try:
            from urllib.parse import urljoin,urlsplit
            url=request.full_url
            for _ in range(10):
                r=self.session.request(request.get_method(),url,headers=dict(request.header_items()),
                    data=request.data,timeout=timeout,stream=True,allow_redirects=self.allowed_hosts is None)
                if self.allowed_hosts is None or r.status_code not in (301,302,303,307,308):break
                target=urljoin(url,r.headers.get('Location',''));r.close();u=urlsplit(target)
                if u.scheme not in ('http','https') or u.hostname not in self.allowed_hosts or u.username or u.password or u.port not in (None,80,443):
                    raise ValueError('短链跳转到了不支持的地址')
                url=target
            else:raise ValueError('短链跳转次数过多')
            if r.status_code>=400:
                err=urllib.error.HTTPError(request.full_url,r.status_code,r.reason,r.headers,io.BytesIO())
                r.close();raise err
            return Response(r)
        except RequestException as exc:
            raise urllib.error.URLError(type(exc).__name__) from None


class Response:
    def __init__(self, response):
        self.response=response;self.status=response.status_code;self.headers=response.headers
    def read(self, size=-1):
        try:return self.response.raw.read(None if size<0 else size,decode_content=True)
        except Exception as exc:raise OSError(type(exc).__name__) from None
    def geturl(self):return self.response.url
    def close(self):self.response.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()


def opener(proxy='', cookiejar=None):
    if proxy.startswith(('socks5://','socks5h://')):return SocksOpener(proxy,cookiejar)
    handlers=[urllib.request.ProxyHandler({'http':proxy,'https':proxy} if proxy else {})]
    if cookiejar is not None:handlers.append(urllib.request.HTTPCookieProcessor(cookiejar))
    return urllib.request.build_opener(*handlers)
