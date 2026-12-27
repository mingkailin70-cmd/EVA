"""只汇总宿主已经分别确认的读取回执，不联网、不授予权限。"""
from dataclasses import dataclass
from urllib.parse import urlsplit
import ipaddress
import re
import unicodedata

import public_web as web
import source_receipt as provenance


@dataclass(frozen=True)
class ConfirmedRead:
    # 仅可信宿主从实际完成的直接读取任务登记生成，不能用模型/HTTP输入构造。
    owner: str
    session: str
    task: str
    request_id: str
    url: str
    term: str
    verify: bool


def _origin_valid(receipt, url):
    if receipt.get("trust") != "origin_tls":
        return False
    if not provenance.valid(dict(receipt, trust="unverified_proxy"), url, "article"):
        return False
    try:
        addresses = receipt["addresses"]
        if not isinstance(addresses, list) or not 1 <= len(addresses) <= 64:
            return False
        peers = [ipaddress.IPv4Address(ip) for ip in addresses]
        return (receipt["peer"] == addresses[0] and receipt["resolver"] == "dns.google"
                and type(receipt["redirects"]) is int and receipt["redirects"] == 0
                and all(ip.is_global and not ip.is_multicast for ip in peers))
    except (ValueError, TypeError, KeyError):
        return False


def _matched_sentences(excerpts, term):
    # 只比较包含检索词的句子。保留数字、单位、否定词和标点，不推断语义。
    def normalize(text):
        return " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    keyword = normalize(term)
    return {normalize(sentence) for text in excerpts
            for sentence in re.split(r"[。！？!?]|\.(?=\s|$)", text)
            if keyword in normalize(sentence)}



def _matched_windows(sentences, term):
    # 精确长片段重合也可能是转载（截取边界/句首尾文字不同），仅标疑似重合。
    # 不用关键词自身或很短的通用表达判重，不作语义/否定推断。
    keyword=" ".join(unicodedata.normalize("NFKC",term).casefold().split())
    width=max(24 if re.search(r"[\u3400-\u9fff]",keyword) else 40,len(keyword)+16)
    windows=set()
    for sentence in sentences:
        if len(sentence)<width:continue
        for match in re.finditer(re.escape(keyword),sentence):
            lo=max(0,match.end()-width)
            hi=min(match.start(),len(sentence)-width)
            windows.update(sentence[i:i+width] for i in range(lo,hi+1))
    return windows


def overlap_keys(excerpts, term):
    """两种读取路径都按命中句及其长片段判重，不据此推断语义。"""
    sentences = _matched_sentences(excerpts, term)
    return sentences | _matched_windows(sentences, term)


def summarize(owner, session, task, term, records, current):
    """records 是宿主同次已完成 ResearchDesk.read_url 的登记与返回值对。"""
    def guard():
        if current(owner, session, task) is not True:
            raise PermissionError("source_summary_scope")
    guard()
    if (type(term) is not str or not 1 <= len(term) <= 60
            or term != term.strip() or any(ord(c) < 32 for c in term)
            or not isinstance(records, (list, tuple)) or not 1 <= len(records) <= 4):
        raise ValueError("bounded_read_records")
    observed, seen_requests, seen_urls = [], set(), set()
    for consent, result in records:
        guard()
        if (type(consent) is not ConfirmedRead or
                (consent.owner, consent.session, consent.task, consent.term) != (owner, session, task, term)
                or not isinstance(consent.request_id, str) or not consent.request_id
                or consent.request_id in seen_requests or consent.url in seen_urls
                or type(consent.verify) is not bool):
            raise PermissionError("source_summary_consent")
        url = consent.url
        parts = urlsplit(url)
        publisher = web.approved_reader_publisher(parts.hostname)
        if web.normalized(url) != url or not url.isascii() or parts.query or not publisher:
            raise PermissionError("source_summary_url")
        seen_requests.add(consent.request_id)
        seen_urls.add(url)
        if result.get("status") != "explicit_url_observed" or len(result.get("pages", [])) != 1:
            raise ValueError("source_summary_result")
        page = result["pages"][0]
        receipt = page["receipt"]
        if page["url"] != url or result["trust"] != receipt["trust"]:
            raise ValueError("source_summary_receipt")
        origin = _origin_valid(receipt, url) if consent.verify else False
        if (consent.verify and not origin or
                not consent.verify and not provenance.valid(receipt, url, "article")):
            raise ValueError("source_summary_transport")
        passages = page["passages"]
        if not isinstance(passages, list) or len(passages) > 4:
            raise ValueError("source_summary_passages")
        hashes = []
        for p in passages:
            text = p["text"]
            if (not isinstance(text, str) or not 0 < len(text) <= 600
                    or term.casefold() not in text.casefold()
                    or provenance.digest(text.encode()) != p["sha256"] or p["sha256"] in hashes):
                raise ValueError("source_summary_passage")
            hashes.append(p["sha256"])
        source = dict(url=url, body_sha256=receipt["digest"], observed_at=receipt["observed_at"],
                      excerpt_sha256=hashes)
        if result["sources"] != ([source] if origin and hashes else []):
            raise ValueError("source_summary_binding")
        observed.append(dict(source, publisher=publisher, trust=receipt["trust"],
                             excerpts=[p["text"] for p in passages] if origin else []))
    # 同发布方或同正文/相同摘录，不能作不同来源计数。
    matches = [o for o in observed if o["trust"] == "origin_tls" and o["excerpt_sha256"]]
    keys = {o["url"]: overlap_keys(o["excerpts"], term) for o in matches}
    pairs, overlaps = [], []
    for i, a in enumerate(matches):
        for b in matches[i+1:]:
            if a["publisher"] == b["publisher"]:
                continue
            pair = (a["url"], b["url"])
            if (a["body_sha256"] == b["body_sha256"]
                    or set(a["excerpt_sha256"]) & set(b["excerpt_sha256"])
                    or keys[pair[0]] & keys[pair[1]]):
                overlaps.append(pair)
            else:
                pairs.append(pair)
    guard()
    return dict(status="distinct_publisher_origin_observations" if pairs else "insufficient_origin_observations",
                term=term, observations=observed, candidate_pairs=pairs, overlapping_pairs=overlaps,
                matching_origin_publisher_count=len({o["publisher"] for o in matches}),
                publisher_independence_verified=False, semantic_agreement_evaluated=False, claim_proven=False)
