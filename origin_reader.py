"""明确选择后核对公开网页。只证明连接身份和原文，不判断内容真假。"""
import http.client
import ipaddress
import json
import os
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


def explicit_data_url(url):
    """Narrow native-confirmed public data shape, not a general query grant."""
    u=urlsplit(url)
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+\.(?:csv|txt)",u.path,re.I):
        return False
    if any(part in (".","..") for part in u.path.split("/")):
        return False
    if not u.query:
        return True
    # ERDDAP-style projection with optional numeric/date filters. No arbitrary
    # URL parameters, credentials, external targets, functions, or decoding/rewrite.
    if not u.path.lower().endswith(".csv"):
        return False
    ident=r"[A-Za-z_][A-Za-z0-9_]*"
    number=r"-?[0-9]+(?:\.[0-9]+)?"
    date=r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}(?::|%3[Aa])[0-9]{2}(?::|%3[Aa])[0-9]{2}Z)?"
    if len(u.query)>512 or not re.fullmatch(ident+r"(?:,"+ident+r")*(?:&"+ident+r"=(?:"+date+"|"+number+r"))*",u.query):
        return False
    projection,*filters=u.query.split("&")
    fields=projection.split(",")
    names=[term.split("=")[0] for term in filters]
    return (len(fields)==len(set(fields)) and len(names)==len(set(names))
            and not any(re.search(r"token|secret|credential|password|api_?key|session|cookie|auth|signature",x,re.I)
                        for x in fields+names))


def explicit_json_enabled():
    return os.environ.get("EVA_EXPLICIT_PUBLIC_JSON") == "1"


def explicit_json_url(url):
    # Only exact, public document/API data URLs, with narrow literal filters.
    if type(url) is not str or not url.isascii() or web.normalized(url)!=url or web.truncated_url(url):
        return False
    u=urlsplit(url)
    if not explicit_public_host(u.hostname) or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,220}",u.path):
        return False
    parts=u.path.strip("/").split("/")
    if "//" in u.path or any(part in ("", ".", "..") for part in parts):return False
    if any(re.search(r"(?:^|[._-])(?:users?|accounts?|auth|oauth|tokens?|credentials?|password|private|personal|sessions?|profiles?|login|logout|signin|signout|admin|billing|payments?|checkout)(?:$|[._-])",part,re.I) for part in parts):return False
    if not (u.path.lower().endswith(".json") or u.path.startswith("/api/") and not u.path.lower().endswith((".csv",".txt"))):return False
    if not u.query:return True
    if len(u.query)>512:return False
    seen=set()
    for item in u.query.split("&"):
        name,eq,value=item.partition("=")
        key=name.lower()
        if not eq or key not in {"locale","type","uid","product","role","level","subject","limit","offset","page","pagesize","format"} or key in seen:
            return False
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}(?:,[A-Za-z0-9][A-Za-z0-9._-]{0,79}){0,9}",value):return False
        if key in {"limit","pagesize","page","offset"} and (not re.fullmatch(r"[0-9]{1,5}",value) or int(value)>(100 if key in {"limit","pagesize"} else 10000)):return False
        seen.add(key)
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


def _read(url, route, guard, *, explicit_host=None, json_records=False):
    u = urlsplit(url)
    if type(json_records) is not bool or (json_records and (not explicit_json_enabled() or explicit_host!=u.hostname or not explicit_json_url(url))):
        raise PermissionError("json_scope")
    data=explicit_host is not None and explicit_data_url(url) and not json_records
    if (url != web.normalized(url) or web.truncated_url(url) or not _allowed(u.hostname,explicit_host) or (u.query and not (data or json_records))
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
                target=(u.path or "/")+("?" + u.query if (data or json_records) and u.query else "")
                conn.request("GET", target, headers={"Host":u.hostname, "Accept-Encoding":"identity",
                             "User-Agent":"EVA-local/1.16", "Connection":"close"})
                with conn.getresponse() as response:
                    mime=response.headers.get_content_type()
                    allowed_mime=("application/json",) if json_records else ("text/csv","text/plain") if data else ("text/html",)
                    if (response.status != 200 or mime not in allowed_mime
                            or response.getheader("Content-Encoding","identity") != "identity"
                            or "attachment" in (response.getheader("Content-Disposition","") or "").casefold()):
                        raise OSError("no_redirects_or_non_html")
                    charset = (response.headers.get_content_charset() or "utf-8").lower()
                    if charset not in (("utf-8",) if data or json_records else ("utf-8","gbk","gb2312","gb18030")):
                        raise OSError("unsupported_charset")
                    chunks = bytearray()
                    limit=262144 if json_records else 1000000 if data else 3500000
                    while len(chunks) <= limit:
                        guard()
                        if time.monotonic()-start > 22:
                            raise TimeoutError()
                        part = response.read1(65536)
                        if not part:
                            break
                        chunks.extend(part)
                    if not chunks or len(chunks)>limit or response.length not in (None,0):
                        raise OSError("body_size")
                    guard()
                    receipt = event(url,chunks,tls_version,cert,round((time.monotonic()-start)*1000),"article")
            finally:
                conn.close()
    if data or json_records: receipt["content_type"]=mime
    receipt.update(trust="origin_tls",peer=ips[0],addresses=ips,resolver="dns.google",redirects=0)
    return chunks.decode(charset), receipt
