"""只读取用户指定的唯一公开JSON数据脚本；不执行、枚举或导航。"""
from html.parser import HTMLParser
import os,re
from urllib.parse import urlsplit
import origin_reader
from ports.web.json_records import observations,pointer_selector
from source_receipt import digest
from ports.web.static_blocks import hidden,VOID


def enabled():
    return os.environ.get("EVA_EXPLICIT_EMBEDDED_JSON")=="1" and origin_reader.explicit_json_enabled()


def public_scope(url):
    # 不授予新域；明确认证/个人路径及编码歧义在读取前拒绝。
    path=urlsplit(url).path
    return not re.search(r"[%]|(?:^|[/._-])(?:auth|oauth|login|logout|signin|signout|account|accounts|user|users|profile|profiles|private|personal|session|sessions|admin|billing|checkout)(?:$|[/._-])",path,re.I)


def selector(term):
    if type(term) is not str or not term.startswith("embed:"):return None
    ident,sep,path=term[6:].partition(":")
    if (not sep or term!=term.strip() or len(term)>60 or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,31}",ident)):
        raise ValueError("embedded_selector")
    pointer=pointer_selector("ptr:"+path)
    return ident,pointer


class ExactDataScript(HTMLParser):
    def __init__(self,ident,guard):
        super().__init__(convert_charrefs=False)
        self.ident=ident;self.guard=guard
        self.count=self.nodes=0
        self.active=False;self.closed_target=False;self.chunks=[];self.size=0;self.stack=[]

    def handle_starttag(self,tag,attrs):
        self.nodes+=1
        if tag=="meta" and (dict(attrs).get("http-equiv") or "").strip().lower()=="refresh":raise ValueError("embedded_redirect")
        if self.nodes%128==0:self.guard()
        if self.nodes>30000:raise ValueError("embedded_node_bound")
        matches=[v for k,v in attrs if k=="id" and v==self.ident]
        excluded=any(blocked for _,blocked in self.stack)
        if tag not in VOID:
            blocked=hidden(tag,dict(attrs)) or tag in {"template","noscript","form","textarea","title","xmp","plaintext","iframe","object","noembed","noframes"}
            self.stack.append((tag,blocked))
            if len(self.stack)>128:raise ValueError("embedded_depth_bound")
        if not matches:return
        self.count+=1
        # 必须唯一，且只有明确数据类型/id；拒src、nonce、事件或其他属性。
        if (excluded or self.count!=1 or tag!="script" or len(attrs)!=2 or len(matches)!=1
                or (dict(attrs).get("type") or "").lower()!="application/json"):
            raise ValueError("embedded_id_scope")
        self.active=True

    def handle_startendtag(self,tag,attrs):
        if tag=="script" or any(k=="id" and v==self.ident for k,v in attrs):raise ValueError("embedded_unclosed")
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)

    def handle_data(self,data):
        if not self.active:return
        self.guard();self.size+=len(data.encode("utf8"))
        if self.size>262144:raise ValueError("embedded_data_bound")
        self.chunks.append(data)

    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                del self.stack[i:];break
        if tag=="script" and self.active:
            self.active=False;self.closed_target=True


def observe(raw,term,guard):
    guard()
    if len(raw.encode("utf8"))>1000000:raise OSError("embedded_html_bound")
    try:
        ident,pointer=selector(term)
        p=ExactDataScript(ident,guard);p.feed(raw);p.close()
        if p.count!=1 or not p.closed_target or p.active:raise ValueError("embedded_target_missing")
        source="".join(p.chunks)
        hits=observations(source,"ptr:"+pointer,guard)
    except (ValueError,RecursionError,UnicodeError) as exc:
        raise OSError("embedded_data_unavailable") from exc
    guard()
    return dict(embedded_id=ident,embedded_sha256=digest(source.encode("utf8")),embedded_bytes=p.size,passages=hits)
