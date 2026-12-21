"""Evidence gate for an authorized browser provider; never fetches URLs."""
from dataclasses import dataclass
from urllib.parse import urlsplit
import ipaddress
import re

@dataclass(frozen=True)
class BrowserPage:
    query: str
    result_title: str
    final_url: str
    title: str
    published: str
    state: str
    visible_body: str = ""

def _public_url(value):
    try:
        u = urlsplit(value)
        host = (u.hostname or "").rstrip(".").lower()
        if u.scheme != "https" or not host or u.username or u.password or u.port not in (None, 443):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return bool(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)) and host.rsplit(".", 1)[-1].isalpha() and not host.endswith((".local", ".internal", ".localhost", ".invalid", ".test", ".example", ".onion", ".lan", ".home.arpa"))
    except ValueError:
        return False

def _normalize(value):
    return " ".join(value.split())

def prepare_evidence(page: BrowserPage, *, query: str, passage: str) -> dict:
    """Only call with the host browser provider's read-only observation.
    The provider must enforce its own navigation policy; URL syntax alone is not DNS validation.
    """
    def decline(reason):
        return {"status": "insufficient_evidence", "reason": reason, "sources": []}
    if not _normalize(query) or _normalize(page.query) != _normalize(query):
        return decline("different_query")
    if page.state in ("login", "challenge", "blocked"):
        return decline("browser_access_restricted")
    if page.state != "body_verified":
        return decline("original_body_unavailable")
    if not _public_url(page.final_url) or not _normalize(page.title) or not _normalize(page.result_title):
        return decline("invalid_source")
    body, excerpt = _normalize(page.visible_body), _normalize(passage)
    if not 16 <= len(excerpt) <= 600 or excerpt not in body:
        return decline("passage_not_in_original_body")
    return {"status":"single_source_reference", "sources":[{
        "url":page.final_url, "title":page.title, "search_hit":page.result_title,
        "published":page.published or None, "passage":excerpt,
    }]}
