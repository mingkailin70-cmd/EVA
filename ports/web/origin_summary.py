"""只汇总宿主已经分别确认的读取回执，不联网、不授予权限。"""
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin
from urllib.parse import urlsplit
import ipaddress
import re
import unicodedata

from .static_blocks import VOID, hidden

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
    records_by_url = {}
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
        meta = page.get("editorial")
        if origin and meta and meta["url"] == url and meta["digest"] == receipt["digest"]:
            records_by_url[url] = meta
        observed.append(dict(source, publisher=publisher, trust=receipt["trust"],
                             excerpts=[p["text"] for p in passages] if origin else []))
    # 同发布方或同正文/相同摘录，不能作不同来源计数。
    matches = [o for o in observed if o["trust"] == "origin_tls" and o["excerpt_sha256"]]
    keys = {o["url"]: overlap_keys(o["excerpts"], term) for o in matches}
    pairs, overlaps, exclusions = [], [], []
    for i, a in enumerate(matches):
        for b in matches[i+1:]:
            pair = (a["url"], b["url"])
            if a["publisher"] == b["publisher"]:
                reason = "same_publisher"
            elif a["body_sha256"] == b["body_sha256"]:
                reason = "same_body"
            elif set(a["excerpt_sha256"]) & set(b["excerpt_sha256"]):
                reason = "same_excerpt"
            elif keys[pair[0]] & keys[pair[1]]:
                reason = "shared_passage"
            elif declared_same_canonical(pair, records_by_url):
                reason = "declared_same_canonical"
            else:
                pairs.append(pair)
                continue
            exclusions.append(dict(urls=pair, reason=reason))
            if reason not in ("same_publisher", "declared_same_canonical"):
                overlaps.append(pair)
    guard()
    return dict(exclusions=exclusions, origin_checks=[compare_origins(pair, records_by_url) for pair in pairs],
                status="distinct_publisher_origin_observations" if pairs else "insufficient_origin_observations",
                term=term, observations=observed, candidate_pairs=pairs, overlapping_pairs=overlaps,
                matching_origin_publisher_count=len({o["publisher"] for o in matches}),
                publisher_independence_verified=False, semantic_agreement_evaluated=False, claim_proven=False)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical, self.links = [], set()
        self.canonical_head, self.in_head, self.inert = [], False, []
        self.head_closed = False
        self.base = None
        self.canonical_seen = 0
        self.standards = set()

    def handle_data(self, data):
        # 仅取连续静态文本中的编号，不把脚本、注释和属性当作正文引用。
        if self.in_head or self.inert or len(self.standards) > 512:
            return
        for match in re.finditer(r"\b(rfc|ecma)[\s-]*([0-9]{1,6})\b", data, re.I):
            self.standards.add(f"{match[1].upper()} {match[2]}")
            if len(self.standards) > 512:
                break

    def handle_starttag(self, tag, attrs):
        if tag == "head" and not self.head_closed and not self.inert:
            self.in_head = True
        elif tag == "body":
            self.head_closed = True
            self.in_head = False
        fields = dict(attrs)
        if tag not in VOID and (self.inert or tag in ("template", "noscript", "script", "style")
                                or hidden(tag, fields)):
            self.inert.append(tag)
        # 仅用明确的静态基址计算指纹，不访问它。歧义时保留绝对链接，放弃编辑来源判断。
        if tag == "base" and "href" in fields and not self.inert:
            value = fields["href"] or ""
            valid = (self.base is None and self.in_head and len(attrs) == len(fields)
                     and value.isascii() and web.normalized(value) == value)
            self.base = value if valid else ""
        url = fields.get("href") or ""
        if tag == "link" and any(k == "rel" and "canonical" in (v or "").lower().split() for k, v in attrs):
            self.canonical_seen += 1
        if tag == "link" and "canonical" in (fields.get("rel") or "").lower().split():
            self.canonical.append(url)
            if (self.in_head and not self.inert and len(attrs) == len(fields)
                    and (fields.get("rel") or "").lower().split() == ["canonical"]):
                self.canonical_head.append(url)
        if tag == "a" and url and not self.inert and sum(k == "href" for k, _ in attrs) == 1:
            self.links.add(url)

    def handle_endtag(self, tag):
        if self.inert and tag == self.inert[-1]:
            self.inert.pop()
        elif tag == "head":
            self.head_closed = True
            self.in_head = False


def _document_key(parts):
    # 只忽略页内锚点及默认端口。路径、参数或协议不同可能指向另一条记录。
    if parts.scheme not in ("http","https") or not parts.hostname or parts.username is not None:
        return None
    try:
        port=parts.port
    except ValueError:
        return None
    if port is None:
        port=443 if parts.scheme=="https" else 80
    fields=(parts.scheme,parts.hostname,str(port),parts.path or "/",parts.query)
    if any("\0" in field for field in fields):
        return None
    return provenance.digest("\0".join(fields).encode())


def _canonical_declaration(links):
    # 只使用唯一、明确的 head canonical，不访问目标，不保存原链接。
    if links.canonical_seen != 1 or len(links.canonical) != 1 or links.canonical != links.canonical_head:
        return None
    url = links.canonical[0]
    if not url.isascii() or web.normalized(url) != url:
        return None
    parts = urlsplit(url)
    if parts.query or parts.fragment or re.search(r"%0[0-9a-f]|%1[0-9a-f]|%7f", url, re.I):
        return None
    return provenance.digest(url.encode())


def declared_same_canonical(pair, records):
    # 页面自述只能降低候选资格，不能证明真实上游或独立性。
    a, b = (records.get(url, {}).get("canonical_declaration") for url in pair)
    return bool((a and b and a == b) or (a and a == provenance.digest(pair[1].encode()))
                or (b and b == provenance.digest(pair[0].encode())))


def editorial_source(url, html, digest):
    """只认回执对应的原站 HTML 和逐页匹配的编辑仓库，不请求页面中的链接。"""
    if provenance.digest(html.encode()) != digest:
        return None
    py = re.fullmatch(r"https://docs\.python\.org/3/library/([\w.-]+)\.html", url)
    mdn = re.fullmatch(r"https://developer\.mozilla\.org/en-US/docs/([A-Za-z0-9_/-]+)", url)
    if py:
        pattern = r"python/cpython/blob/(?:main|3\.\d+)/Doc/library/" + re.escape(py[1]) + r"\.rst"
        repo = "python/cpython"
    elif mdn:
        pattern = "mdn/content/blob/main/files/en-us/" + re.escape(mdn[1].lower()) + r"/index\.md"
        repo = "mdn/content"
    else:
        pattern = repo = None
    links = _Links()
    links.feed(html)
    links.close()
    if len(links.links) > 4096:
        return None
    source = None
    declaration = _canonical_declaration(links)
    if links.base != "" and pattern and declaration == provenance.digest(url.encode()):
        sources = [x for x in links.links if re.fullmatch(
            r"https://github\.com/" + pattern + r"(?:\?plain=1)?", x)]
        if len(sources) == 1:
            source = sources[0]
    if not source:
        repo = None
    # 只保留引用指纹，避免把未获准的外链或查询串交给模型和浏览器。
    refs = set()
    for link in links.links:
        try:
            if links.base == "" and not urlsplit(link).scheme:
                continue
            target = urlsplit(urljoin(links.base or url, link))
        except ValueError:
            return None
        key = _document_key(target)
        if key:
            refs.add(key)
    # HTML 中的编号只表示页面提及，不证明该陈述由该标准直接支撑。
    standards = links.standards
    if len(standards) > 512:
        return None
    return dict(url=url, digest=digest, repo=repo, source=source,
                refs=sorted(refs), standards=sorted(standards),
                canonical_declaration=declaration)


def compare_origins(pair, records):
    """只判别可观察的联系，不以缺少链接推断独立原创。"""
    result = dict(urls=pair, editorial_sources=[], status="unknown", factual_independence_verified=False)
    a, b = (records.get(url) for url in pair)
    if not a or not b:
        return result
    result["editorial_sources"] = [r["source"] for r in (a, b) if r["source"]]
    standards = sorted(set(a["standards"]) & set(b["standards"]))
    shared = sorted(set(a["refs"]) & set(b["refs"]))
    result.update(common_standards=standards[:8], shared_link_count=len(shared), link_fingerprints=shared[:3])
    directions = []
    for i, (url, other) in enumerate(zip(pair, (b, a))):
        u = urlsplit(url)
        if _document_key(u) in other["refs"]:
            directions.append("B→A" if i == 0 else "A→B")
    if directions:
        return dict(result, status="cross_reference", directions=directions)
    if standards or shared:
        return dict(result, status="shared_upstream")
    if a["repo"] and b["repo"] and a["repo"] != b["repo"]:
        result["status"] = "distinct_editorial_sources"
    return result
