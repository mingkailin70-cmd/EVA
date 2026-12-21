"""Bounded HTTPS reader for a host-authorized public connection, not a proxy fallback."""
import http.client
import ipaddress
import socket
import ssl
from time import monotonic
from urllib.parse import urljoin,urlsplit
from dataclasses import dataclass
from fake_ip_dns import resolve,public
from evidence import _public_url

@dataclass(frozen=True)
class Page:
    url: str
    html: str
    hops: tuple

def remaining(deadline):
    delay=deadline-monotonic()
    if delay<=0: raise TimeoutError("read_deadline")
    return min(delay,4)

def _request(host, target, address, deadline):
    ctx=ssl.create_default_context()
    with socket.create_connection((address,443),remaining(deadline)) as raw:
        with ctx.wrap_socket(raw,server_hostname=host) as tls:
            if ipaddress.ip_address(tls.getpeername()[0])!=ipaddress.ip_address(address):
                raise OSError("unexpected_peer")
            conn=http.client.HTTPSConnection(host,timeout=remaining(deadline))
            conn.sock=tls
            try:
                tls.settimeout(remaining(deadline))
                conn.request("GET",target,headers={"Accept":"text/html","Accept-Encoding":"identity","Connection":"close","User-Agent":"EVA-Research/1.2"})
                response=conn.getresponse()
                if response.status!=200: return response.status,response.getheader("Location"),""
                if response.headers.get_content_type()!="text/html" or response.getheader("Content-Encoding","identity").lower()!="identity":
                    raise ValueError("unsupported_body")
                body=bytearray()
                while len(body)<=524288:
                    tls.settimeout(remaining(deadline))
                    data=response.read1(16384)
                    if not data: break
                    body.extend(data)
                if len(body)>524288: raise ValueError("body_too_large")
                return 200,None,body.decode(response.headers.get_content_charset() or "utf-8",errors="replace")
            finally:
                conn.close()

def read(url, *, deadline, allowed_hosts, resolver=resolve, request=_request):
    seen=[]
    for attempt in range(4):
        remaining(deadline)
        if (not _public_url(url) or len(url)>2048 or any(ord(c)<32 or c=="\\" for c in url)
                or url in seen):
            raise ValueError("unsafe_target")
        u=urlsplit(url)
        host=u.hostname.lower()
        if host not in allowed_hosts: raise ValueError("host_not_authorized")
        addresses=list(resolver(host))
        if not addresses or not all(public(ipaddress.ip_address(x)) for x in addresses):
            raise ValueError("non_public_destination")
        target=(u.path or "/")+("?" + u.query if u.query else "")
        status,location,body=request(host,target,addresses[0],deadline)
        seen.append(url)
        if status==200: return Page(url,body,tuple(seen))
        if status not in (301,302,303,307,308) or not location:
            raise OSError("body_http_"+str(status))
        url=urljoin(url,location)
    raise ValueError("too_many_redirects")
