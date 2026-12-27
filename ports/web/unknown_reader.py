"""单次明确新域读取：可信本机宿主专用，不提供模型或通用HTTP授权。"""
from dataclasses import dataclass
from threading import Lock
import re,time
from urllib.parse import urlsplit

import origin_reader
import public_web as web
from source_receipt import digest, valid
from ports.web.web_session import TextBlocks


@dataclass(eq=False,frozen=True)
class UnknownProposal:
    url:str
    host:str
    term:str
    publisher:str="unknown_not_verified"
    network_path:str="Google Public DNS via existing proxy; direct TLS to pinned public IPv4"
    notice:str="目标站点将看到本机出口地址；未知发布方，非可信引用；仅本次明确确认，不自动跳转。"
    seconds:int=60


class UnknownRead:
    """单次用户本机输入；宿主必须显示完整 proposal 并获得独立明确同意。"""
    def __init__(self,owner,session,task,current,url,term):
        if current(owner,session,task) is not True:
            raise PermissionError()
        if (type(url) is not str or not url.isascii() or not url.isprintable() or
                web.normalized(url)!=url or web.truncated_url(url) or type(term) is not str or not 1<=len(term.strip())<=60
                or any(ord(c)<32 for c in term)):
            raise ValueError("unsupported_explicit_url")
        u=urlsplit(url)
        if (not origin_reader.explicit_public_host(u.hostname) or u.hostname in web.READERS
                or u.query or u.fragment or u.username or u.password or u.port is not None
                or re.search(r"%0[0-9a-f]|%1[0-9a-f]|%7f",u.path,re.I)):
            raise PermissionError("unsupported_new_host")
        self.owner,self.session,self.task,self.current=owner,session,task,current
        self.proposal=UnknownProposal(url,u.hostname,term.strip())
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
        a=web.Article();a.feed(html)
        title=next((t for tag,t in a.blocks if tag=="title"),"")
        challenge=re.search(r"<(?:form|iframe|div)\b[^>]{0,2048}(?:captcha|challenge-form|cf-chl|geetest)",html,re.I)
        if challenge or not title or re.search(r"captcha|access denied|just a moment|sign in|人机验证|安全验证|登录|验证中心",title,re.I):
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
        return dict(url=proposal.url,publisher=proposal.publisher,receipt=r,passages=hits,sources=[],
                    trust="origin_tls_unknown_publisher",publisher_independence_verified=False,claim_proven=False)
