"""Compare two actually approved unknown-publisher prose observations, not claims."""
from dataclasses import dataclass
import json
import os
from urllib.parse import urlsplit

from source_receipt import digest
from .origin_summary import (_origin_valid, editorial_source, overlap_keys,
                             declared_same_canonical, compare_origins)


def enabled():
    return os.environ.get("EVA_PUBLIC_TEXT_COMPARE")=="1"


@dataclass(frozen=True)
class TextEvidence:
    binding:tuple
    url:str
    term:str
    body_sha256:str
    observed_at:str
    passages:tuple
    editorial_json:str


def capture(binding,proposal,html,receipt,hits,blocks):
    """Only called by completed trusted UnknownRead, on its exact original bytes."""
    if not enabled() or proposal.visual or proposal.json_records:
        return None
    try:
        raw=html.encode("utf-8")
        if (len(raw)!=receipt["bytes"] or digest(raw)!=receipt["digest"]
                or not _origin_valid(receipt,proposal.url) or len(hits)>4):
            return None
        passages=[]
        for item in hits:
            # 原正文块、片段位置、全文块及片段哈希都需对应真实原始响应。
            text=item["text"];index=item["text_block"];start=item["start"];end=item["end"]
            if (type(index) is not int or not 1<=index<=len(blocks)
                    or type(start) is not int or type(end) is not int
                    or not 1<=start<=end<=len(blocks[index-1])
                    or type(text) is not str or not 1<=len(text)<=590
                    or proposal.term.casefold() not in text.casefold()
                    or blocks[index-1][start-1:end]!=text
                    or digest(text.encode("utf-8"))!=item["sha256"]
                    or digest(blocks[index-1].encode("utf-8"))!=item["block_sha256"]):
                return None
            passages.append((text,item["sha256"],index,start,end,item["block_sha256"]))
        editorial=editorial_source(proposal.url,html,receipt["digest"])
        return TextEvidence(tuple(binding),proposal.url,proposal.term,receipt["digest"],
                            receipt["observed_at"],tuple(passages),
                            json.dumps(editorial,ensure_ascii=True,separators=(",",":")))
    except (KeyError,TypeError,ValueError,AttributeError):
        return None


def compare(first,second,binding):
    """Only compare immutable internal records from separately approved reads."""
    if (not enabled() or type(first) is not TextEvidence or type(second) is not TextEvidence
            or first.binding!=tuple(binding) or second.binding!=tuple(binding)
            or first.url==second.url or first.term!=second.term):
        raise PermissionError("text_comparison_scope")
    pair=(first.url,second.url)
    observations=[]
    for evidence in (first,second):
        observations.append(dict(url=evidence.url,body_sha256=evidence.body_sha256,
            observed_at=evidence.observed_at,trust="origin_tls_unknown_publisher",
            passages=[dict(text=t,sha256=h,text_block=i,start=s,end=e,block_sha256=b)
                      for t,h,i,s,e,b in evidence.passages]))
    records={e.url:json.loads(e.editorial_json) for e in (first,second)}
    records={k:v for k,v in records.items() if v and v["url"]==k and
             v["digest"]==(first.body_sha256 if k==first.url else second.body_sha256)}
    overlap=[]
    if urlsplit(first.url).hostname==urlsplit(second.url).hostname:
        overlap.append("same_host")
    if first.body_sha256==second.body_sha256:overlap.append("same_body")
    if {p[1] for p in first.passages}&{p[1] for p in second.passages}:
        overlap.append("same_excerpt")
    a,b=([p[0] for p in e.passages] for e in (first,second))
    if overlap_keys(a,first.term)&overlap_keys(b,first.term):overlap.append("shared_passage")
    if declared_same_canonical(pair,records):overlap.append("declared_same_canonical")
    origin=compare_origins(pair,records)
    if origin["status"] in ("cross_reference","shared_upstream"):
        overlap.append(origin["status"])
    state=("insufficient" if not a or not b else "overlap_observed" if
           any(x in overlap for x in ("same_body","same_excerpt","shared_passage"))
           else "distinct_text_observed")
    # 不同页面/不同文字不等于事实独立，也不是一致性或正确性结论。
    return dict(comparison=state,relation="possible_shared_source" if overlap else "unknown",
                overlap=overlap,origin_check=origin,term=first.term,observations=observations,
                publisher_independence_verified=False,factual_independence_verified=False,
                claim_proven=False,sources=[],writes=0)
