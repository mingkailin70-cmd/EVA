"""公开检索只展示发现链接，原文核对单列。"""
import base64
import http.client
import re
import ssl
import time
from html.parser import HTMLParser
from ports.web.static_blocks import StaticBlocks
from urllib.parse import parse_qs, quote, unquote, urlsplit, urlunsplit

from research import network
import source_receipt as provenance

ENGINES = {
    "百度": "https://www.baidu.com/s?wd=",
    "Bing": "https://cn.bing.com/search?q=",
    "DuckDuckGo": "https://html.duckduckgo.com/html/?q=",
}
# 代理不暴露实际源站 IP。自动取文明确限制到审查过的主机。
READERS = {"docs.python.org", "www.fuzhou.gov.cn", "wlj.fuzhou.gov.cn",
           "www.fujian.gov.cn", "www.gov.cn", "developer.mozilla.org",
           "learn.microsoft.com", "docs.github.com", "www.w3.org"}


# 允许出版方子域，不通过任意结果链接访问代理后的内部服务。
PUBLISHERS = {"python.org","runoob.com","mozilla.org","datacamp.com","cnblogs.com",
              "csdn.net","tencent.com","pythonlang.cn","baidu.com","ctrip.com","sohu.com",
              "w3.org","github.com","microsoft.com","wikipedia.org","meipian.cn","baike.com"}
def publisher(host):
    return next((d for d in PUBLISHERS if host==d or host.endswith("."+d)),host)


def approved_reader_publisher(host):
    """仅按已审核的完整主机名开放正文读取。"""
    if host not in READERS:
        return None
    # 同一城市的两个站点归为一组，避免重复计数。
    if host in ("www.fuzhou.gov.cn", "wlj.fuzhou.gov.cn"):
        return "fuzhou.gov.cn"
    if host == "www.fujian.gov.cn":
        return "fujian.gov.cn"
    if host == "www.gov.cn":
        return "gov.cn"
    return publisher(host)


def readable(host):
    return host in READERS or host.endswith((".gov.cn",".edu.cn")) or publisher(host) in PUBLISHERS


def normalized(url):
    if not url or len(url)>2048 or re.search(r"[\x00-\x20\\]",url):
        return None
    try:
        u=urlsplit(url)
        if u.scheme!="https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}",u.netloc):
            return None
        if u.netloc.endswith((".local",".internal",".localhost",".lan",".invalid",".home.arpa")):
            return None
        return u._replace(fragment="").geturl()
    except ValueError:
        return None


def truncated_url(url):
    # 仅识别末尾显式省略标记；不推测或补全地址，普通文件扩展名不受影响。
    if not isinstance(url, str):
        return False
    try:
        path = unquote(urlsplit(url).path).rstrip("/")
        return path.endswith(("...", "\u2026"))
    except ValueError:
        return False


class BaiduSearchStopped(ValueError):
    """百度跳转或验证时暂停尝试，不追随、不重发。"""
    def __init__(self,reason):
        super().__init__(reason)
        self.reason=reason


def fetch(url,route,guard,events):
    u=urlsplit(url)
    if normalized(url)!=url or truncated_url(url) or not readable(u.netloc) and u.netloc not in {urlsplit(x).netloc for x in ENGINES.values()}:
        raise ValueError("不支持该站点")
    start=time.monotonic()
    guard()
    ctx=ssl.create_default_context()
    if not ctx.check_hostname or ctx.verify_mode!=ssl.CERT_REQUIRED:
        raise OSError("TLS validation unavailable")
    c=http.client.HTTPSConnection("127.0.0.1",route[0],timeout=7,context=ctx)
    c.set_tunnel(u.netloc,443)
    try:
        c.connect()
        guard()
        tls=c.sock.version()
        cert=c.sock.getpeercert(binary_form=True)
        if not cert:raise OSError("missing TLS peer certificate")
        target=urlunsplit(("","",u.path or "/",u.query,""))
        c.request("GET",target,headers={"User-Agent":"EVA-local/1.8","Accept-Encoding":"identity"})
        res=c.getresponse()
        # 响应头晚到时先核对取消状态，避免继续读取已撤销任务的正文。
        guard()
        if u.hostname=="www.baidu.com" and res.status in (301,302,303,307,308):
            raise BaiduSearchStopped("redirect")
        if res.status!=200 or res.headers.get_content_type()!="text/html":
            raise OSError("未取得公开网页")
        raw=res.read(3500001)
        guard()
        if len(raw)>3500000:
            raise OSError("页面超过读取上限")
        ev=provenance.event(url,raw,tls,cert,round((time.monotonic()-start)*1000))
        ev["host"]=u.netloc
        events.append(ev)
        charset=res.headers.get_content_charset() or "utf-8"
        return raw.decode(charset if charset in ("utf-8","gbk","gb2312","gb18030") else "utf-8","replace")
    finally:
        c.close()


def destination(url):
    if not url:
        return None
    try:
        u=urlsplit(url)
        if u.hostname in ("www.bing.com","cn.bing.com") and u.path=="/ck/a":
            item=parse_qs(u.query).get("u",[""])[0]
            if item.startswith("a1"):
                url=base64.urlsafe_b64decode(item[2:]+"===").decode()
        if u.hostname in ("duckduckgo.com","html.duckduckgo.com") and u.path=="/l/":
            url=parse_qs(u.query).get("uddg",[""])[0]
        return normalized(url)
    except (ValueError,UnicodeError):
        return None


class SearchPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.heading=False
        self.link=None
        self.hits={}

    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="div" and "result" in (a.get("class") or "").split():
            self.baidu_url=normalized(a.get("mu"))
        if tag in ("h2","h3"):
            self.heading=True
        if tag=="a" and (self.heading or "result__a" in (a.get("class") or "").split()):
            href=a.get("href") or ""
            target=destination(href)
            if target and target.startswith("https://www.baidu.com/link?"):
                target=getattr(self,"baidu_url",None) or target
                self.baidu_url=None
            self.link=(target,[])

    def handle_data(self,text):
        if self.link:
            self.link[1].append(text)

    def handle_endtag(self,tag):
        if tag in ("h2","h3"):
            self.heading=False
        if tag=="a" and self.link:
            url,parts=self.link
            self.link=None
            title=" ".join("".join(parts).split())
            if url and title and len(self.hits)<12:
                self.hits[url]=title[:160]


class Article(StaticBlocks):
    tags={"p","h1","title"}
    def __init__(self):
        super().__init__()
        self.blocks=[]

    def emit(self,tag,line):
        self.blocks.append((tag,line))


def candidate_reason(url, observed, *, approved_only=False, has_link=True):
    # 复用原因分类，保持分阶段阅读的严格白名单。
    u=urlsplit(url)
    return ("search_receipt_missing" if not observed else
            "truncated_url" if truncated_url(url) else
            "provider_redirect" if u.hostname=="www.baidu.com" else
            "unsupported_host" if not (approved_reader_publisher(u.hostname)
                if approved_only else readable(u.hostname)) else
            "non_ascii_url" if not url.isascii() else
            "query_url" if u.query else
            "source_link_missing" if not has_link else None)


def find(query, engine, route, guard, events):
    page=SearchPage()
    expected=ENGINES[engine]+quote(query,safe="")
    before=len(events)
    html=fetch(expected,route,guard,events)
    if len(events)==before+1:
        events[-1]["phase"]="search"
    observed=events[-1] if len(events)==before+1 and provenance.valid(events[-1],expected,"search") else None
    if engine=="百度" and re.search(r"<title[^>]*>[^<]*(安全验证|验证码)",html):
        raise ValueError("百度要求验证，已停止百度请求")
    page.feed(html)
    hits=[]
    first_by_publisher={}
    for i,(url,title) in enumerate(page.hits.items(),1):
        u=urlsplit(url)
        org=approved_reader_publisher(u.hostname) or publisher(u.hostname)
        reason=candidate_reason(url, observed)
        hit=dict(id=i,title=title,url=url,host=u.hostname,
                 search_event=before if observed else None,
                 search_sha256=observed["digest"] if observed else None,
                 readable=reason is None,truncated=truncated_url(url),
                 publisher=org,read_state="candidate" if reason is None else "unreadable",
                 read_reason=reason,duplicate_publisher_of=first_by_publisher.get(org))
        # 同一发布方的多个入口仍保留链接，但不能视为独立证据。
        first_by_publisher.setdefault(org,i)
        hits.append(hit)
    return hits


def inspect_hit(hit, query, route, guard, events, views=None):
    if not hit["readable"]:
        hit["read_state"]="unreadable"
        hit["read_reason"]=hit.get("read_reason") or "not_readable"
        return None
    article=Article()
    before=len(events)
    # 只记录本次已授权读取的状态；未完成的读取不能成为证据。
    hit.update(read_state="unreadable",read_reason="fetch_failed")
    try:
        html=fetch(hit["url"],route,guard,events)
    except (OSError,http.client.HTTPException,ValueError):
        guard()
        raise
    if len(events)!=before+1:
        hit["read_reason"]="article_receipt_missing"
        return None
    events[-1]["phase"]="article"
    if not provenance.valid(events[-1],hit["url"],"article"):
        hit["read_reason"]="article_receipt_invalid"
        return None
    events[-1]["source_id"]=hit["id"]
    article.feed(html)
    title=next((line[:180] for tag,line in article.blocks if tag=="title"),"")
    if not title or any(x in title.casefold() for x in ("captcha","access denied","人机验证","just a moment","安全验证","百度验证","登录","sign in")):
        hit["read_reason"]="missing_or_blocked_title"
        return None
    if views is not None:
        views.append((hit,html))
    events[-1]["page_title"]=title
    # 只回传原文中同时含全部主题词的连续文字，不把检索摘要当正文。
    terms = re.findall(r"\w+",query.casefold())
    excerpts=[]
    for tag,line in article.blocks:
        if tag!="p" or len(line)<(15 if re.search(r"[\u3400-\u9fff]",query) else 40):
            continue
        for start in range(0,min(len(line),4096),240):
            excerpt=line[start:start+440]
            if terms and all(t in excerpt.casefold() for t in terms):
                if excerpt not in excerpts:
                    excerpts.append(excerpt)
                break
        if len(excerpts)==4:
            break
    hit.update(read_state="matched_original" if excerpts else "no_matching_original",
               read_reason=None if excerpts else "no_matching_paragraph")
    return excerpts
