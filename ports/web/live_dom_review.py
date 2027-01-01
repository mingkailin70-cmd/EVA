"""Review a bounded rendered DOM snapshot without promoting it to origin evidence."""
from datetime import datetime, timezone
import json
import re
import secrets

from .live_dom import LiveDOMObservation, _LIVE_DOM
from source_receipt import digest

# 复用已有可见文字过滤与遮挡检测，仅为接受的正文附加不含id/class/属性的XML位置。
_LOCATED_DOM = _LIVE_DOM.replace(
    'if(!bad&&text&&!blocked.test(text))out.push(text);',
    """if(!bad&&text&&!blocked.test(text)){
      const parts=[];
      let e=block;
      for(;e&&e!==document.body;e=e.parentElement){
        const tag=e.localName;
        if(!/^[a-z][a-z0-9-]{0,31}$/.test(tag)||parts.length>=20){bad=true;break;}
        let n=1;
        for(let p=e.previousElementSibling;p;p=p.previousElementSibling){
          if(p.localName===tag)n++;
          if(n>99999){bad=true;break;}
        }
        if(bad)break;
        parts.push(tag+':nth-of-type('+n+')');
      }
      if(!bad&&e===document.body&&parts.length)
        out.push({text,tag:block.localName,locator:'body>'+parts.reverse().join('>')});
    }""")
if _LOCATED_DOM == _LIVE_DOM:
    raise RuntimeError("DOM position rule mismatch")
_LOCATOR = re.compile(r"body(?:>[a-z][a-z0-9-]{0,31}:nth-of-type\([1-9][0-9]{0,4}\)){1,20}\Z")


class LiveDOMReview(LiveDOMObservation):
    """Host-only preview and one confirmation within the original approved page lease.

    The exact CDP/page/frame/loader/body-receipt and trusted runtime are inherited
    from LiveDOMObservation. Re-observe only the same bounded visible text blocks;
    there is no navigation, search, script execution in the page world, or retry.
    """

    def __init__(self,*args,**kwargs):
        self.cancelled=False
        self.pending=None
        super().__init__(*args,**kwargs)

    def _guard(self):
        if self.cancelled:
            raise PermissionError("live_page_scope_changed")
        super()._guard()

    def observe(self):
        raise PermissionError("live_page_explicit_review_required")

    def cancel(self):
        with self.lock:
            self.cancelled=True
            self.pending=None

    def _result(self,state,**evidence):
        return dict(channel="authorized_live_dom_review",state=state,
                    trust="rendered_unverified",sources=[],lines=[],
                    url=self.binding[3],body_sha256=self.binding[4],
                    snapshot_scope="bounded_visible_text_blocks",**evidence)

    def _capture(self):
        try:
            records=self._read_dom(_LOCATED_DOM)
            if type(records) is not list or len(records)>32:
                return "rendered_unavailable",None,None
            seen=set()
            for row in records:
                if (type(row) is not dict or set(row)!={"text","tag","locator"}
                        or type(row["text"]) is not str or not 1<=len(row["text"])<=512
                        or any(ord(c)<32 for c in row["text"])
                        or row["tag"] not in ("p","h1","h2","h3")
                        or type(row["locator"]) is not str or len(row["locator"])>512
                        or not _LOCATOR.fullmatch(row["locator"]) or row["locator"] in seen):
                    return "rendered_unavailable",None,None
                seen.add(row["locator"])
            raw=json.dumps(records,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf-8")
            snapshot=digest(raw)
            normalize=lambda value:"".join(value.casefold().split())
            lines=[dict(row,position=i,text_sha256=digest(row["text"].encode("utf-8")))
                   for i,row in enumerate(records,1)
                   if all(normalize(t) in normalize(row["text"]) for t in self.terms)][:8]
            return ("rendered_observed" if lines else "rendered_no_match"),snapshot,lines
        except PermissionError as exc:
            if str(exc)=="live_page_identity_changed":
                return "rendered_page_changed",None,None
            raise
        except Exception:
            return "rendered_unavailable",None,None
        finally:
            self._guard()

    def preview(self):
        with self.lock:
            if self.used:raise PermissionError("live_page_observation_used")
            self.used=True
        self._guard()
        state,snapshot,lines=self._capture()
        if state!="rendered_observed":
            return self._result(state)
        with self.lock:
            self._guard()
            nonce=secrets.token_hex(24)
            self.pending=(nonce,snapshot)
            result=self._result("rendered_preview",nonce=nonce,
                                rendered_snapshot_sha256=snapshot,
                                observed_at=datetime.now(timezone.utc).isoformat())
            result["lines"]=lines
            return result

    def confirm(self,nonce,*,confirmed,send_one):
        if not callable(send_one):
            raise PermissionError("trusted_local_receiver_required")
        with self.lock:
            if type(nonce) is not str or not self.pending or self.pending[0]!=nonce:
                raise PermissionError("live_page_review_used")
            _,expected=self.pending
            self.pending=None
        if confirmed is not True:
            return self._result("dismissed")
        self._guard()
        state,snapshot,lines=self._capture()
        if state in ("rendered_page_changed","rendered_unavailable"):
            return self._result(state)
        # 同一loader仍可能被页面脚本改写；只有实际重新读取的同一有界快照可交付。
        if snapshot!=expected or state!="rendered_observed":
            return self._result("rendered_changed")
        result=self._result("rendered_confirmed",rendered_snapshot_sha256=snapshot,
                            observed_at=datetime.now(timezone.utc).isoformat())
        result["lines"]=lines
        self._guard()
        if send_one(result)!=1:
            raise OSError("live_page_review_first_byte_unavailable")
        return self._result("delivered")
