"""Bounded fixed-Wikipedia relevance. Never rewrites the query or returns a citation."""
import ctypes
import re
import unicodedata
from functools import lru_cache


def compact(value):
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()

@lru_cache(maxsize=2048)
def simplified(value):
    if not any("\u3400" <= c <= "\u9fff" for c in value):
        return value
    # Convert only the comparison key. Original user query, titles and text survive unchanged.
    kernel = getattr(ctypes, "windll", None)
    if kernel is None:
        return value
    fn = kernel.kernel32.LCMapStringEx
    n = fn("zh-CN", 0x02000000, value, -1, None, 0, None, None, 0)
    if not n:
        return value
    out = ctypes.create_unicode_buffer(n)
    if not fn("zh-CN", 0x02000000, value, -1, out, n, None, None, 0):
        return value
    return out.value

def key(value, chinese):
    v = compact(value)
    return simplified(v) if chinese else v

def choose_hit(rows, query, chinese):
    """No fuzzy or silent top-one fallback. Conflicting page IDs require user review."""
    hits = []
    rejected = []
    for row in rows[:5]:
        row = row if isinstance(row, dict) else {}
        title, ident = row.get("title"), row.get("pageid")
        if (not isinstance(title, str) or not title.strip() or len(title) > 200 or
            any(c in title for c in ":/\\?#%") or title.strip() in (".","..") or
            any(unicodedata.category(c).startswith("C") for c in title) or
            type(ident) is not int or ident < 1 or row.get("ns",0) != 0):
            rejected.append("invalid_article_hit")
            continue
        hits.append({"title":title,"hit_id":ident})
    matches = [h for h in hits if key(h["title"],chinese) == key(query,chinese)]
    d = {"hits":hits, "rejected_hits":rejected, "selected":None, "reason":None}
    if not hits:
        d["reason"] = "no_eligible_hit" if rows else "no_search_hits"
    elif not matches:
        d["reason"] = "no_matching_title"
    elif len({h["hit_id"] for h in matches}) > 1:
        d["reason"] = "ambiguous_matching_ids"
    else:
        h = matches[0]
        d["selected"] = dict(h)
        d["reason"] = "exact_title" if compact(h["title"])==compact(query) else "chinese_variant_title"
    return d

def body_excerpt(lines, title, chinese):
    stats = {"checked":0,"too_short":0,"topic_absent":0,"topic_not_in_excerpt":0}
    needle = key(title, chinese)
    for raw in lines[:12]:
        # Only bounded excerpts containing the comparison key may be displayed.
        line = " ".join(raw.split())[:4000]
        stats["checked"] += 1
        if len(line) < (12 if chinese else 36):
            stats["too_short"] += 1
            continue
        if needle not in key(line, chinese):
            stats["topic_absent"] += 1
            continue
        excerpts = [line[:320]]
        if len(line)>320:
            # Overlap ensures a topic near a chunk boundary isn't silently cut away.
            excerpts.extend(line[i:i+320] for i in range(200,len(line),200))
        for excerpt in excerpts:
            if len(excerpt) >= (12 if chinese else 36) and needle in key(excerpt,chinese):
                return excerpt, stats
        stats["topic_not_in_excerpt"] += 1
    return None, stats


import json
import time
from html.parser import HTMLParser
from urllib.parse import urlencode

class Refusal(ValueError):
    pass

def positive(n):
    return type(n) is int and n>0

class TextParas(HTMLParser):
    """Extract plain paragraph text only; no input-supplied tag, attribute or URL reaches Edge."""
    disallow={"script","iframe","frame","object","embed","form","base"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paras=[];self.buf=None;self.skip=0;self.n=0
    def handle_starttag(self,tag,attrs):
        # 元数据不参与段落提取，也不会送入浏览器。
        if tag in ("meta","link"):return
        if tag in self.disallow: raise Refusal("active_markup_refused")
        attrs=dict(attrs)
        if any(x.casefold() in {"redirectmsg","redirecttext"} for x in (attrs.get('class') or '').split()):
            raise Refusal("redirect_page_refused")
        if tag in ("style","template","noscript"):self.skip+=1
        elif self.skip:return
        elif tag=="p":
            if self.buf is not None:self.handle_endtag("p")
            self.buf=[]; self.n=0
        elif tag=="br" and self.buf is not None:self.buf.append(" ")
    def handle_endtag(self,tag):
        if tag in ("style","template","noscript"):self.skip=max(0,self.skip-1)
        elif not self.skip and tag=="p" and self.buf is not None:
            if len(self.paras)<12:self.paras.append("".join(self.buf))
            self.buf=None
    def handle_data(self,data):
        if not self.skip and self.buf is not None and self.n<4000:
            s=data[:4000-self.n];self.buf.append(s);self.n+=len(s)

def obj(data,media):
    if media.partition(";")[0].strip().lower()!="application/json":
        raise Refusal("response_not_json")
    def pairs(kv):
        ans={}
        for k,v in kv:
            if k in ans:raise Refusal("duplicate_json_field")
            ans[k]=v
        return ans
    try:v=json.loads(data.decode("utf-8"),object_pairs_hook=pairs)
    except (UnicodeError,json.JSONDecodeError,RecursionError) as e:raise Refusal("invalid_json") from e
    if not isinstance(v,dict) or "error" in v or "errors" in v or "warnings" in v:raise Refusal("api_rejected")
    return v

def observe(q,host,get,guard,decision):
    def get_json(params,phase):
        guard(); path="/w/api.php?"+urlencode(params)
        data,media=get(path,phase,time.monotonic()+10)
        guard();return obj(data,media)
    try:
        idx=get_json(dict(action="query",generator="search",gsrsearch=q,gsrnamespace=0,gsrlimit=5,prop="info",formatversion=2,format="json"),"search")
        query=idx.get("query",{})
        if not isinstance(query,dict):raise Refusal("invalid_search")
        if query.get("redirects") or query.get("interwiki"):raise Refusal("search_redirect_refused")
        rows=query.get("pages",[])
        if not isinstance(rows,list) or len(rows)>5:raise Refusal("invalid_search")
        decision.update(choose_hit(rows,q,host=="zh.wikipedia.org"))
        chosen=decision["selected"]
        if not chosen:return dict(status=decision["reason"])
        same=[p for p in rows if isinstance(p,dict) and p.get("pageid")==chosen["hit_id"] and p.get("title")==chosen["title"]]
        if len(same)!=1:raise Refusal("nonunique_search_identity")
        row=same[0]
        if "invalid" in row or "missing" in row or "redirect" in row:raise Refusal("search_page_not_direct")
        if row.get("ns")!=0 or not positive(row.get("lastrevid")):raise Refusal("search_revision_missing")
        chosen["revid"]=row["lastrevid"]
        resp=get_json(dict(action="parse",pageid=chosen["hit_id"],prop="text|revid",formatversion=2,format="json"),"article_parse")
        p=resp.get("parse")
        if not isinstance(p,dict):raise Refusal("invalid_parse")
        if p.get("redirects") or resp.get("redirects"):raise Refusal("parse_redirect_refused")
        if not positive(p.get("pageid")) or p["pageid"]!=chosen["hit_id"]:raise Refusal("article_id_mismatch")
        if p.get("title")!=chosen["title"]:raise Refusal("article_title_mismatch")
        if not positive(p.get("revid")) or p["revid"]!=chosen["revid"]:raise Refusal("article_revision_mismatch")
        markup=p.get("text")
        if not isinstance(markup,str) or not markup.strip() or len(markup)>2_500_000:raise Refusal("invalid_article_html")
        guard()
        filtered=TextParas();filtered.feed(markup);filtered.close();filtered.handle_endtag("p")
        if not filtered.paras:raise Refusal("no_article_paragraphs")

        excerpt, stats = body_excerpt(filtered.paras, chosen["title"], host=="zh.wikipedia.org")
        if not excerpt:
            raise Refusal("no_supported_excerpt")
        return dict(status="unverified_body", title=chosen["title"], pageid=chosen["hit_id"],
                    revid=chosen["revid"], body=excerpt, sources=[],
                    url=f"https://{host}/w/index.php?oldid={chosen['revid']}")
    except Refusal as e:
        return dict(status=str(e))
