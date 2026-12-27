"""单次明确新域读取：可信本机宿主专用，不提供模型或通用HTTP授权。"""
from dataclasses import dataclass
from threading import Lock
import csv,re,time
from urllib.parse import urlsplit

import origin_reader
import public_web as web
from source_receipt import digest, valid
from ports.web.web_session import TextBlocks, navigation_candidates


@dataclass(eq=False,frozen=True)
class UnknownProposal:
    url:str
    host:str
    term:str
    publisher:str="unknown_not_verified"
    network_path:str="Google Public DNS via existing proxy; direct TLS to pinned public IPv4"
    notice:str="目标站点将看到本机出口地址；未知发布方，非可信引用；仅本次明确确认，不自动跳转。"
    seconds:int=60
    visual:bool=False


class ChallengeArticle(web.Article):
    # HTML parser decodes attribute entities, unlike the raw-markup fallback below.
    challenge = False

    def handle_starttag(self, tag, attrs):
        if tag == "input" and any(k == "type" and (v or "").strip().lower() == "password" for k,v in attrs):
            self.challenge = True
        if tag in ("form", "iframe", "div", "input", "textarea") and any(
                re.search(r"captcha|challenge-form|cf-chl|geetest", v or "", re.I) for _,v in attrs):
            self.challenge = True
        super().handle_starttag(tag, attrs)


def year_month(term):
    # 明确的年月选择只比较首两列，不猜测哪一列是日期或单位。
    m=re.fullmatch(r"ym:([0-9]{4})-(0[1-9]|1[0-2])",term)
    return tuple(map(int,m.groups())) if m and int(m[1])>0 else None


def matching_month(line,expected,is_csv):
    try:
        cols=next(csv.reader([line],strict=True)) if is_csv else line.split(maxsplit=2)
    except csv.Error:
        return False
    if len(cols)<2:return False
    year,month=(part.strip() for part in cols[:2])
    return (bool(re.fullmatch(r"[0-9]{4}",year)) and
            bool(re.fullmatch(r"0?[1-9]|1[0-2]",month)) and
            (int(year),int(month))==expected)


class UnknownRead:
    """单次用户本机输入；宿主必须显示完整 proposal 并获得独立明确同意。"""
    def __init__(self,owner,session,task,current,url,term,*,visual=False):
        if current(owner,session,task) is not True:
            raise PermissionError()
        if (type(url) is not str or not url.isascii() or not url.isprintable() or
                web.normalized(url)!=url or web.truncated_url(url) or type(term) is not str or not 1<=len(term.strip())<=60
                or any(ord(c)<32 for c in term)):
            raise ValueError("unsupported_explicit_url")
        u=urlsplit(url)
        if (not origin_reader.explicit_public_host(u.hostname) or u.hostname in web.READERS
                or (u.query and not origin_reader.explicit_data_url(url)) or u.fragment or u.username or u.password or u.port is not None
                or re.search(r"%0[0-9a-f]|%1[0-9a-f]|%7f",u.path,re.I)):
            raise PermissionError("unsupported_new_host")
        if origin_reader.explicit_data_url(url) and term.strip().startswith("ym:") and not year_month(term.strip()):
            raise ValueError("data_year_month_selector")
        if type(visual) is not bool:raise ValueError("visual_option")
        self.owner,self.session,self.task,self.current=owner,session,task,current
        self.proposal=UnknownProposal(url,u.hostname,term.strip(),visual=visual)
        self.route=web.network()
        self.end=time.monotonic()+60
        self.lock=Lock()
        self.used=False
        self.cancelled=False

    def cancel(self,owner):
        with self.lock:
            if owner!=self.owner:raise PermissionError()
            self.cancelled=True

    def guard(self):
        with self.lock:
            if self.cancelled or time.monotonic()>=self.end:
                raise PermissionError("expired_or_cancelled")
        if self.current(self.owner,self.session,self.task) is not True or web.network()!=self.route:
            self.cancel(self.owner)
            raise PermissionError("scope_or_route_changed")

    def confirm(self,owner,proposal):
        self.guard()
        with self.lock:
            if owner!=self.owner or proposal is not self.proposal or self.used or self.cancelled:
                raise PermissionError("new_host_confirmation")
            self.used=True
        # 不修改全局白名单；仅此次精确目标，复用原站固定IP、SNI证书及无跳转。
        html,r=origin_reader._read(proposal.url,self.route,self.guard,explicit_host=proposal.host)
        self.guard()
        if (r.get("trust")!="origin_tls" or r.get("redirects")!=0
                or not valid(dict(r,trust="unverified_proxy"),proposal.url,"article")):
            raise OSError("new_host_receipt")
        if origin_reader.explicit_data_url(proposal.url):
            # Data is a literal in-memory observation, never HTML/OCR/navigation.
            if (r.get("content_type") not in ("text/csv","text/plain")
                    or digest(html.encode("utf8"))!=r.get("digest")
                    or re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]",html)
                    or re.search(r"^\s*\ufeff?\s*<|<(?:html|head|title|body|form|iframe)\b|^\s*(?:captcha|access denied|just a moment|sign[ -]?in)\b",
                                 html,re.I)):
                raise OSError("new_host_data_unavailable")
            # 物理行仅由 CR/LF 分隔；Unicode 段落符属于单元格内容。
            lines=re.split(r"\r\n?|\n",html)
            if lines and lines[-1]=="":lines.pop()
            if len(lines)>20000 or any(len(line)>4096 for line in lines):
                raise OSError("new_host_data_size")
            hits=[]
            ym=year_month(proposal.term)
            is_csv=urlsplit(proposal.url).path.lower().endswith(".csv")
            for i,line in enumerate(lines,1):
                if i % 256 == 0:self.guard()
                if ym:
                    matched=matching_month(line,ym,is_csv)
                    start=0
                else:
                    m=re.search(re.escape(proposal.term),line,re.I)
                    matched=bool(m)
                    start=max(0,m.start()-180) if m else 0
                if matched:
                    piece=line[start:start+590]
                    hit=dict(text=piece,sha256=digest(piece.encode()),line=i)
                    if piece!=line:
                        hit.update(start=start+1,end=start+len(piece),line_sha256=digest(line.encode()))
                    hits.append(hit)
                    if len(hits)>=4:break
            self.guard()
            return dict(url=proposal.url,publisher=proposal.publisher,receipt=r,passages=hits,sources=[],
                        trust="origin_tls_unknown_publisher",publisher_independence_verified=False,
                        claim_proven=False,navigation=[],data_observation="literal_physical_lines",
                        **({"data_selector":"first_two_fields_year_month"} if ym else {}))
        a=ChallengeArticle();a.feed(html);a.close()
        title=next((t for tag,t in a.blocks if tag=="title"),"")
        challenge=re.search(r"<(?:form|iframe|div)\b[^>]{0,2048}(?:captcha|challenge-form|cf-chl|geetest)",html,re.I)
        if a.challenge or challenge or not title or re.search(r"captcha|access denied|just a moment|sign in|人机验证|安全验证|登录|验证中心",title,re.I):
            raise OSError("new_host_challenge")
        parser=TextBlocks();parser.feed(html);parser.flush()
        hits=[]
        for line in dict.fromkeys(parser.lines):
            m=re.search(re.escape(proposal.term),line,re.I)
            if not m or len(line)<20:continue
            start=max(0,m.start()-180);piece=line[start:start+590]
            hits.append(dict(text=piece,sha256=digest(piece.encode())))
            if len(hits)>=4:break
        self.guard()
        # 原站连接身份并不证明发布方独立或内容真实，不加入九域来源列表。
        result=dict(url=proposal.url,publisher=proposal.publisher,receipt=r,passages=hits,sources=[],
                    trust="origin_tls_unknown_publisher",publisher_independence_verified=False,claim_proven=False,
                    navigation=navigation_candidates(proposal.url,html,r,explicit_host=proposal.host))
        if proposal.visual and not hits:
            # Only UTF-8 bytes that reproduce the original receipt may be rendered.
            # Other encodings deliberately remain text-only.
            if digest(html.encode("utf8")) != r["digest"]:
                result["visual"]=dict(state="visual_unavailable",trust="visual_unreviewed",lines=[],sources=[])
            else:
                import background_view
                result["visual"]=background_view.observe(html,[proposal.term],self.guard)
            result["visual"].update(url=proposal.url,body_sha256=r["digest"])
        self.guard()
        return result
