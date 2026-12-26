"""Per-run host observation; deliberately no API for granting verified-source trust."""
from datetime import datetime, timezone
import hashlib
import re


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def event(url, raw, tls, cert, elapsed, phase=None):
    return {"url":url,"digest":digest(raw),"bytes":len(raw),"tls":tls,
            "tls_peer_sha256":digest(cert),"tls_hostname_checked":True,
            "status":200,"observed_at":datetime.now(timezone.utc).isoformat(),
            "ms":elapsed, "phase":phase, "trust":"unverified_proxy"}


def valid(e, url, phase):
    return (isinstance(e,dict) and e.get("url")==url and e.get("phase")==phase
            and e.get("status")==200 and e.get("tls_hostname_checked") is True
            and e.get("trust")=="unverified_proxy" and type(e.get("bytes")) is int and e["bytes"]>0
            and isinstance(e.get("observed_at"),str) and e.get("tls") in ("TLSv1.2","TLSv1.3")
            and all(isinstance(e.get(k),str) and re.fullmatch("[a-f0-9]{64}",e[k])
                    for k in ("digest","tls_peer_sha256")))


def receipt(request_id, source_id, url, text, search, article, *, expected_search, expected_article, revision=None):
    """Called only by host with events created during *this* approved request."""
    if (type(source_id) is not int or source_id<1 or not isinstance(text,str) or not text
            or not valid(search,expected_search,"search")
            or not valid(article,expected_article,"article")
            or (revision is None and expected_article!=url)):
        return None
    if revision is not None and (type(revision) is not int or revision<1):
        return None
    return {"request_id":request_id,"source_id":source_id,"url":url,"trust":"unverified_proxy",
            "version_type":"declared_wiki_revision" if revision else "observed_response_sha256",
            "revision_id":revision,"search_sha256":search["digest"],"body_sha256":article["digest"],
            "excerpt_sha256":digest(text.encode("utf-8")),"observed_at":article["observed_at"],
            "tls":article["tls"],"tls_peer_sha256":article["tls_peer_sha256"],
            "independent_origin_verified":False}
