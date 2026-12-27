"""明确选择后核对公开网页。只证明连接身份和原文，不判断内容真假。"""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import urlsplit

import public_web as web
from source_receipt import event


def explicit_public_host(host):
    """只接受完整规范公网形态域名；DNS 仍必须真实验证所有 A 记录。"""
    if (type(host) is not str or len(host)>253 or
            not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host)
            or web.normalized("https://"+host+"/")!="https://"+host+"/"
            or host.endswith((".test",".example",".onion",".arpa"))):
        return False
    return True


def _allowed(host, explicit_host):
    return host in web.READERS or (host==explicit_host and explicit_public_host(host))


def addresses(host, route, guard, *, explicit_host=None):
    # 解析方只收到已审域名。HTTP CONNECT 使用本机已有的代理端口。
    if not _allowed(host,explicit_host):
        raise PermissionError()
    guard()
    c = http.client.HTTPSConnection("127.0.0.1", route[0], context=ssl.create_default_context(), timeout=6)
    c.set_tunnel("dns.google", 443)
    try:
        c.connect()
        guard()
        c.request("GET", "/resolve?name=" + host + "&type=A", headers={"Accept":"application/dns-json"})
        r = c.getresponse()
        if r.status != 200:
            raise OSError("dns_status")
        data = r.read(65537)
        if len(data) > 65536:
            raise OSError("dns_size")
        result = json.loads(data)
    finally:
        c.close()
    guard()
    if (not isinstance(result, dict) or result.get("Status") != 0 or result.get("TC") is not False
            or result.get("Question") != [{"name":host+".", "type":1}]):
        raise OSError("dns_question")
    answers = result.get("Answer")
    if not isinstance(answers, list) or any(type(a) is not dict for a in answers):
        raise OSError("dns_empty")
    ips = [ipaddress.IPv4Address(a["data"]) for a in answers if a.get("type") == 1]
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_private
                      or ip.is_loopback or ip.is_link_local or ip.is_unspecified for ip in ips):
        raise OSError("dns_not_public")
    return [str(ip) for ip in ips]


def read(url, route, guard):
    # 原站核验和 Bing 正文仍使用现有九域，不能从前端传入新域。
    return _read(url,route,guard)


def _read(url, route, guard, *, explicit_host=None):
    u = urlsplit(url)
    if (url != web.normalized(url) or web.truncated_url(url) or not _allowed(u.hostname,explicit_host) or u.query
            or not url.isascii() or not url.isprintable()):
        raise PermissionError()
    start = time.monotonic()
    ips = addresses(u.hostname, route, guard) if explicit_host is None else addresses(u.hostname,route,guard,explicit_host=explicit_host)
    guard()
    # 使用数字地址建立连接，不再解析。SNI、Host、证书仍使用原域名。
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
        tcp.settimeout(7)
        tcp.connect((ips[0], 443))
        if tcp.getpeername() != (ips[0],443):
            raise OSError("peer_changed")
        guard()
        context=ssl.create_default_context()
        if not context.check_hostname or context.verify_mode!=ssl.CERT_REQUIRED:
            raise OSError("tls_validation_unavailable")
        with context.wrap_socket(tcp,server_hostname=u.hostname) as tls:
            tls_version = tls.version()
            cert = tls.getpeercert(binary_form=True)
            if not cert or tls.version() not in ("TLSv1.2","TLSv1.3") or tls.getpeername() != (ips[0],443):
                raise OSError("tls_peer")
            guard()
            conn = http.client.HTTPConnection(u.hostname)
            conn.sock = tls
            conn.auto_open = False
            try:
                conn.request("GET", u.path or "/", headers={"Host":u.hostname, "Accept-Encoding":"identity",
                             "User-Agent":"EVA-local/1.16", "Connection":"close"})
                with conn.getresponse() as response:
                    if (response.status != 200 or response.headers.get_content_type() != "text/html"
                            or response.getheader("Content-Encoding","identity") != "identity"
                            or "attachment" in (response.getheader("Content-Disposition","") or "").casefold()):
                        raise OSError("no_redirects_or_non_html")
                    charset = (response.headers.get_content_charset() or "utf-8").lower()
                    if charset not in ("utf-8","gbk","gb2312","gb18030"):
                        raise OSError("unsupported_charset")
                    chunks = bytearray()
                    while len(chunks) <= 3500000:
                        guard()
                        if time.monotonic()-start > 22:
                            raise TimeoutError()
                        part = response.read1(65536)
                        if not part:
                            break
                        chunks.extend(part)
                    if not chunks or len(chunks)>3500000 or response.length not in (None,0):
                        raise OSError("body_size")
                    guard()
                    receipt = event(url,chunks,tls_version,cert,round((time.monotonic()-start)*1000),"article")
            finally:
                conn.close()
    receipt.update(trust="origin_tls",peer=ips[0],addresses=ips,resolver="dns.google",redirects=0)
    return chunks.decode(charset), receipt
