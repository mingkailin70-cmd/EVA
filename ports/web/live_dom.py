"""Trusted host adapter for an already authorized isolated live browser page.
No navigation, network request, remote script injection or source verification."""
import json
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from background_view import _DOM
import source_receipt as provenance

# Reuse the offline DOM rules; sample multiple points and require the text parent.
_LIVE_DOM = _DOM.replace(
    "const at=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);\n         return !at||!block.contains(at);",
    """return [[.2,.2],[.2,.8],[.5,.5],[.8,.2],[.8,.8]].some(([x,y])=>{
           const at=document.elementFromPoint(r.left+x*r.width,r.top+y*r.height);
           return !at||!n.parentElement.contains(at);
         });""")
if _LIVE_DOM == _DOM:
    raise RuntimeError("DOM rule mismatch")


class LiveDOMObservation:
    """One host-owned page, navigation loader and original receipt. Host current()
    must prove the CDP session identity, exact scope, isolated trusted runtime,
    source receipt and no unauthorized network/script execution for this page.
    Host must arrange bounded execution and revoke/cancel its existing page lease.
    """
    def __init__(self, cdp, page_id, frame_id, loader_id, url, html, receipt, terms,
                 current, seconds=10):
        raw = html.encode("utf8")
        u = urlsplit(url)
        origin = receipt.get("trust") if isinstance(receipt, dict) else None
        if (u.scheme != "https" or not u.hostname or u.username or u.password
                or u.query or u.fragment or not url.isascii()
                or not all(type(v) is str and 1 <= len(v) <= 128
                           for v in (page_id, frame_id, loader_id))
                or origin not in ("unverified_proxy", "origin_tls")
                or (origin == "origin_tls" and receipt.get("redirects") != 0)
                or not provenance.valid(dict(receipt, trust="unverified_proxy"), url, "article")
                or len(raw) > 1_048_576 or receipt["bytes"] != len(raw)
                or receipt["digest"] != provenance.digest(raw)
                or type(terms) not in (tuple,list) or not 1 <= len(terms) <= 4
                or any(type(t) is not str or not 1 <= len(t.strip()) <= 60
                       or any(ord(c)<32 for c in t) for t in terms)
                or not callable(current) or type(seconds) is not int or not 1 <= seconds <= 10):
            raise PermissionError("invalid_live_page_scope")
        self.cdp, self.current = cdp, current
        self.binding = (page_id, frame_id, loader_id, url, receipt["digest"])
        self.terms = tuple(terms)
        self.until = monotonic() + seconds
        self.used = False
        self.lock = Lock()
        self._guard()

    def _guard(self):
        if (monotonic() >= self.until or self.current(self.cdp, self.binding) is not True
                or monotonic() >= self.until):
            raise PermissionError("live_page_scope_changed")

    def _send(self, method, params=None):
        self._guard()
        result = self.cdp.send(method, params or {})
        self._guard()
        return result

    def _check_frame(self):
        f = self._send("Page.getFrameTree")["frameTree"]["frame"]
        # CDP may put a same-document hash route in a separate field.
        if (f.get("urlFragment") or f.get("unreachableUrl")
                or (f.get("id"), f.get("loaderId"), f.get("url")) != self.binding[1:4]):
            raise PermissionError("live_page_identity_changed")

    def observe(self):
        with self.lock:
            if self.used:
                raise PermissionError("live_page_observation_used")
            self.used = True
        self._guard()
        result = dict(channel="authorized_live_dom", state="rendered_unavailable",
                      trust="rendered_unverified", sources=[], lines=[],
                      url=self.binding[3], body_sha256=self.binding[4])
        try:
            self._check_frame()
            # Execute only our fixed read operation in a separate JS world, not webpage JS.
            world = self._send("Page.createIsolatedWorld", {
                "frameId": self.binding[1], "worldName": "eva-authorized-live-dom"
            })
            # A stable frame ID alone does not bind the newly created world to
            # the original document. Recheck before reading and gate the read
            # inside the same JS task against intervening route changes.
            self._check_frame()
            expected = json.dumps(self.binding[3])
            answer = self._send("Runtime.evaluate", {
                "contextId": world["executionContextId"],
                "expression": "location.href === " + expected + " ? (" + _LIVE_DOM + ")() : null",
                "returnByValue": True, "timeout": 1500
            })
            self._check_frame()
            if answer.get("exceptionDetails"):
                return result
            lines = answer["result"].get("value")
            if type(lines) is not list or len(lines)>32 or any(type(x) is not str or len(x)>512 for x in lines):
                return result
            normalize = lambda x: "".join(x.casefold().split())
            lines = [dict(text=line) for line in lines if
                     all(normalize(t) in normalize(line) for t in self.terms)][:8]
            return dict(result, state="rendered_observed" if lines else "rendered_no_match",
                        lines=lines)
        except PermissionError:
            raise
        except Exception:
            return result
        finally:
            self._guard()
