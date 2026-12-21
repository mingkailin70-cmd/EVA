"""Fixed-source transport selection. Never changes system routes or accepts arbitrary URLs."""
import urllib.request,urllib.parse,ipaddress,socket,ssl,http.client,time
from dataclasses import dataclass
HOSTS=frozenset(('api.github.com','api.stackexchange.com','zh.wikipedia.org','en.wikipedia.org'))
@dataclass(frozen=True)
class Path:
    host:str
    mode:str
    target:str
    port:int

def choose(host,*,settings=None,lookup=None):
    if host not in HOSTS: raise ValueError("source_not_allowed")
    proxy=(settings or urllib.request.getproxies)().get('https')
    if proxy:
        u=urllib.parse.urlsplit(proxy)
        if u.scheme!='http' or u.hostname not in ('127.0.0.1','localhost') or u.username is not None or not u.port or u.path not in ('','/') or u.query or u.fragment:
            raise OSError('unsupported_proxy')
        return Path(host,'system_proxy','127.0.0.1',u.port)
    rows=(lookup or socket.getaddrinfo)(host,443,type=socket.SOCK_STREAM)
    ips=[ipaddress.ip_address(row[4][0]) for row in rows]
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local for ip in ips):raise OSError('no_verified_public_address')
    return Path(host,'direct',str(ips[0]),443)

class Pinned(http.client.HTTPSConnection):
    def connect(self):
        sock=socket.create_connection((self.ip,443),self.timeout)
        try:
            if ipaddress.ip_address(sock.getpeername()[0])!=ipaddress.ip_address(self.ip):
                raise OSError('peer_mismatch')
            self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except BaseException:
            sock.close()
            raise

def open_request(host,*,approved,deadline,allow_direct=False):
    if approved is not True:raise PermissionError('needs_confirmation')
    if not allow_direct and not urllib.request.getproxies().get('https'):raise OSError('no_proxy_direct_off')
    path=choose(host)
    remaining=deadline-time.monotonic()
    if remaining<=0:raise TimeoutError
    opts=dict(timeout=min(5,remaining),context=ssl.create_default_context())
    if path.mode=='system_proxy':
        c=http.client.HTTPSConnection(path.target,path.port,**opts)
        c.set_tunnel(host,443)
    else:
        if not allow_direct:raise OSError('direct_disabled')
        c=Pinned(host,443,**opts)
        c.ip=path.target
    return c,path.mode
