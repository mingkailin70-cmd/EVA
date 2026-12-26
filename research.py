"""固定百科查询，确认票据不持久化。"""
import http.client
import secrets
import ssl
import threading
import time
import urllib.request
from urllib.parse import urlsplit

import wiki_read
import network_fingerprint
import source_receipt as provenance
from urllib.parse import urlencode

_lock = threading.Lock()
_jobs = {}


def _proxy_port():
    u = urlsplit(urllib.request.getproxies().get("https", ""))
    if (u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost")
            or not u.port or u.username is not None or u.path not in ("", "/") or u.query or u.fragment):
        raise OSError("unsupported proxy")
    return u.port


def network():
    # Read-only loopback-proxy and Windows IPv4/IPv6 route/interface identity.
    try:
        port=_proxy_port()
        fingerprint=network_fingerprint.current(port)
        if _proxy_port()!=port:
            raise OSError("proxy changed during sample")
        return port,fingerprint
    except Exception as exc:
        network_fingerprint.invalidate()
        raise OSError("network unavailable or changed") from exc


def run(p, owner):
    action = p.get("action")
    now = time.monotonic()
    with _lock:
        for key in list(_jobs):
            if now >= _jobs[key]["expires"]:
                del _jobs[key]
        if action == "prepare":
            if not isinstance(p.get("query"), str) or len(_jobs) >= 32:
                raise ValueError()
            q = " ".join(p["query"].split())
            if not 2 <= len(q) <= 90:
                raise ValueError()
            host = "zh.wikipedia.org" if any("\u3400" <= c <= "\u9fff" for c in q) else "en.wikipedia.org"
            key = secrets.token_urlsafe(22)
            ticket = dict(id=key, query=q, host=host)
            _jobs[key] = dict(ticket=ticket, owner=owner, expires=now+90, route=network(), running=False)
            return ticket
        key = p.get("id")
        j = _jobs.get(key) if isinstance(key, str) else None
        if not j or j["owner"] != owner:
            raise ValueError()
        if action == "cancel":
            del _jobs[key]
            return dict(status="cancelled")
        if action != "confirm" or j["running"] or any(p.get(k) != v for k,v in j["ticket"].items()):
            raise ValueError()
        j["running"] = True

    host = j["ticket"]["host"]
    deadline = min(j["expires"], now+20)
    events = []

    def guard():
        if time.monotonic() >= deadline or j["route"] != network():
            raise OSError("network changed or deadline reached")
        with _lock:
            if _jobs.get(key) is not j:
                raise OSError("cancelled")

    def get(path, phase, _deadline):
        guard()
        start = time.monotonic()
        ctx=ssl.create_default_context()
        if not ctx.check_hostname or ctx.verify_mode!=ssl.CERT_REQUIRED:
            raise OSError("TLS validation unavailable")
        c = http.client.HTTPSConnection("127.0.0.1", j["route"][0], timeout=6,context=ctx)
        c.set_tunnel(host, 443)
        try:
            c.connect()
            guard()
            tls = c.sock.version()
            cert=c.sock.getpeercert(binary_form=True)
            if not cert:raise OSError("missing TLS peer certificate")
            c.request("GET", path, headers={"User-Agent":"EVA-local/1.5","Accept-Encoding":"identity"})
            res = c.getresponse()
            if res.status != 200:
                raise OSError("no redirect")
            body = res.read(4500001)
            guard()
            if len(body) > 4500000:
                raise OSError("body too large")
            events.append(provenance.event("https://"+host+path,body,tls,cert,
                         round(1000*(time.monotonic()-start)), "article" if phase=="article_parse" else phase))
            return body, res.getheader("Content-Type","")
        finally:
            c.close()

    try:
        info = {}
        result = wiki_read.observe(j["ticket"]["query"],host,get,guard,info)
        guard()
        if result.get("status")=="unverified_body":
            search="https://"+host+"/w/api.php?"+urlencode(dict(action="query",generator="search",
                gsrsearch=j["ticket"]["query"],gsrnamespace=0,gsrlimit=5,prop="info",formatversion=2,format="json"))
            article="https://"+host+"/w/api.php?"+urlencode(dict(action="parse",pageid=result["pageid"],
                prop="text|revid",formatversion=2,format="json"))
            permanent=f"https://{host}/w/index.php?oldid={result['revid']}"
            receipt=provenance.receipt(key,result["pageid"],permanent,result["body"],events[0],events[1],
                expected_search=search,expected_article=article,revision=result["revid"]) if len(events)==2 and result["url"]==permanent else None
            if not receipt:
                result={"status":"source_binding_missing"}
            else:
                result["receipt"]=receipt
        with _lock:
            if _jobs.pop(key,None) is not j or time.monotonic() >= deadline:
                raise OSError()
            return dict(result, events=events, id=key, hits=info.get("hits",[]), sources=[])
    finally:
        with _lock:
            _jobs.pop(key,None)
