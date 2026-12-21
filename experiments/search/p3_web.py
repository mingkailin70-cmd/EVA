"""Read-only P3 orchestration. The host alone supplies network observations."""
import re
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4
from evidence import BrowserPage, prepare_evidence, _public_url

@dataclass(frozen=True)
class Hit:
    title: str
    url: str

@dataclass(frozen=True)
class Receipt:
    request_id: str
    clicked_url: str
    page: BrowserPage
    destination_verified: bool
    tls_verified: bool
    redirects_verified: bool

def normalize_query(q):
    if type(q) is not str or any(ord(ch)<32 for ch in q):
        return ""
    q=" ".join(q.split())
    return q if 1<=len(q)<=240 and "://" not in q else ""

# 若首条网页不可核验，尝试后面的检索结果；只有正文证据才可引用。
def grounded_passage(body, query):
    if type(body) is not str:
        return ""
    text = " ".join(body.split())[:12000]
    noise = {"how", "should", "what", "where", "does", "this", "that", "with", "about", "please", "would"}
    words = {w for w in re.findall(r"[a-z]{3,}", query.lower()) if w not in noise}
    for part in re.findall(r"[\u4e00-\u9fff]+", query):
        words.update(part[i:i+2] for i in range(len(part)-1))
    if not words:
        return ""
    candidates = []
    for sentence in re.split(r"(?<=[。！？.!?])\s*|\s{2,}", text):
        for offset in range(0, len(sentence), 360):
            part = sentence[max(0,offset-60):offset+360].strip()
            hits = sum(w in part.lower() for w in words)
            if hits >= min(2,len(words)) and len(part)>=16:
                candidates.append((hits,part))
    return max(candidates,key=lambda x:x[0])[1] if candidates else ""

def run_web(query, confirmed_query, provider, *, deadline=None):
    start=monotonic()
    deadline=min(start+12,deadline) if deadline is not None else start+12
    stages={}
    hits=[]
    sources=[]
    def stop(status,reason,attempts=()):
        return dict(status=status,reason=reason,results=hits,sources=sources,
                    stage_ms=stages,body_attempts=list(attempts),writes=0)
    q=normalize_query(query)
    if not q or confirmed_query!=q:
        return stop("confirmation_required","confirm_exact_public_query")
    if provider is None:
        return stop("unavailable","authorized_provider_unavailable")
    ident=uuid4().hex
    t=monotonic()
    try:
        found=provider.search(q,request_id=ident,deadline=deadline)
    except (OSError,TimeoutError):
        found=None
    stages['search']=round((monotonic()-t)*1000)
    if type(found) not in (list,tuple) or monotonic()>=deadline:
        return stop("unavailable","search_unavailable")
    seen=set()
    for h in found[:12]:
        if type(h) is Hit and type(h.title) is str and h.title.strip() and type(h.url) is str and _public_url(h.url) and h.url not in seen:
            seen.add(h.url)
            hits.append(dict(title=h.title.strip()[:160],url=h.url))
    if not hits:
        return stop("insufficient_evidence","no_valid_search_results")
    stages['body'] = stages['citation'] = 0
    attempts = []
    for hit in hits[:3]:
        if monotonic() >= deadline:
            break
        t = monotonic()
        try:
            r = provider.read(hit['url'],query=q,request_id=ident,deadline=deadline)
        except (OSError,TimeoutError):
            r = None
        stages['body'] += round((monotonic()-t)*1000)
        if (monotonic()>=deadline or type(r) is not Receipt or r.request_id!=ident or r.clicked_url!=hit['url']
                or type(r.page) is not BrowserPage or any(v is not True for v in (r.destination_verified,r.tls_verified,r.redirects_verified))):
            attempts.append({"url":hit['url'],"reason":"original_body_not_verified"})
            continue
        t = monotonic()
        excerpt = grounded_passage(r.page.visible_body,q)
        evidence = prepare_evidence(r.page,query=q,passage=excerpt)
        stages['citation'] += round((monotonic()-t)*1000)
        if evidence['sources']:
            sources.extend(evidence['sources'])
            return stop("single_source_reference","original_passage_verified_not_cross_checked",attempts)
        attempts.append({"url":hit['url'],"reason":evidence.get('reason') if excerpt else "no_relevant_original_passage"})
    return stop("discovery_only",attempts[-1]["reason"] if attempts else "deadline",attempts)


def run_web_research(session, request_id, question, confirmed_query, *, provider=None):
    # 实验入口只保留请求校验和结果封装，不依赖日程、数据库或模型。
    if (type(session) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session)
            or type(request_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{12,64}", request_id)):
        raise ValueError("identity")
    data = run_web(question, confirmed_query, provider)
    return {"state": data["status"], "observations": [{"tool": "web.research", "data": data}],
            "writes": 0}, 200
