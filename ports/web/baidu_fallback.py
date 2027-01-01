"""百度补充发现：无可读候选或明确第二轮无新增时，仍需单独确认。"""
from dataclasses import dataclass
from urllib.parse import quote, urlsplit
import re

import public_web as web
import source_receipt as provenance
from .unknown_reader import ChallengeArticle


@dataclass(eq=False, frozen=True)
class BaiduProposal:
    query: str
    engine: str = "百度"


def reason(scope, query):
    """仅按已观察的Bing候选判断是否可预览补充发现，不发送请求。"""
    if not scope.queries or query != scope.queries[-1] or set(scope.searches) != set(scope.queries):
        return None
    if not any(row["eligible"] for rows in scope.parsed_by_query.values() for row in rows):
        return "no_readable_bing_candidates"
    if len(scope.queries)>1:
        latest={row["url"] for row in scope.parsed_by_query[query]}
        earlier={row["url"] for q in scope.queries[:-1] for row in scope.parsed_by_query[q]}
        if not latest-earlier:
            return "no_new_candidate_urls"
    return None


def prepare(scope, owner, query):
    scope.guard()
    with scope.lock:
        scope.guard()
        # 原Bing已完成且发现无可读候选/第二轮无新增；仍只消耗一次独立确认。
        if (owner != scope.owner or scope.proposal is not None
                or getattr(scope, "_baidu_proposal", None) is not None
                or reason(scope,query) is None):
            raise PermissionError("baidu_fallback_not_available")
        proposal = BaiduProposal(query)
        scope._baidu_proposal = proposal
        return proposal


def confirm(scope, owner, exact_confirmed_proposal):
    scope.guard()
    with scope.lock:
        scope.guard()
        if (owner != scope.owner or scope.proposal is not None
                or not isinstance(exact_confirmed_proposal, BaiduProposal)
                or exact_confirmed_proposal is not getattr(scope, "_baidu_proposal", None)
                or getattr(scope, "_baidu_attempted", False)):
            raise PermissionError("baidu_fallback_confirmation_required")
        # 发出前消耗，失败/未知结果均不自动重试。
        scope._baidu_attempted = True
    query = exact_confirmed_proposal.query
    expected = web.ENGINES["百度"] + quote(query, safe="")
    events = []
    html = web.fetch(expected, scope.route, scope.guard, events)
    scope.guard()
    if len(events) != 1:
        raise OSError("baidu_search_receipt")
    receipt = events[0]
    receipt["phase"] = "search"
    if not provenance.valid(receipt, expected, "search"):
        raise OSError("baidu_search_receipt")
    # 复用未知域的表单/属性实体解码，只识别并暂停，不处理验证。
    article = ChallengeArticle()
    article.feed(html); article.close()
    title = next((s for tag, s in article.blocks if tag == "title"), "")
    if article.challenge or not title or re.search(r"captcha|access denied|just a moment|sign[ -]?in|log[ -]?in|人机验证|安全验证|百度验证|登录|验证中心|验证码", title, re.I):
        raise web.BaiduSearchStopped("challenge_or_unreadable")
    page = web.SearchPage()
    page.feed(html)
    hits = []
    for url, text in page.hits.items():
        u = urlsplit(url)
        if (web.normalized(url) != url or (not url.isascii() and not web.truncated_url(url)) or u.query
                or u.hostname == "www.baidu.com" or u.hostname == "baidu.com"):
            continue
        # 仅供人查看及显式重新确认地址，不生成正文读取票据。
        hits.append(dict(url=url, title=text, host=u.hostname, eligible=False,
                         **({'truncated': True} if web.truncated_url(url) else {}),
                         separately_readable=not web.truncated_url(url) and web.approved_reader_publisher(u.hostname) is not None))
    with scope.lock:
        scope.guard()
        if scope.proposal is not None:
            raise PermissionError("source_selection_already_started")
        return dict(engine="百度", query=query, hits=hits, receipt=receipt.copy(),
                    sources=[], trust="unverified_proxy", discovery_only=True)
