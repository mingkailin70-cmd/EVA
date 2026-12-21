"""Bind an approved host search to a verified semantic HTML read."""
from html.parser import HTMLParser
from evidence import BrowserPage
from p3_web import Receipt
from verified_https import read as read_https

class Article(HTMLParser):
    omitted={"script","style","template","nav","aside","footer","noscript","form","svg"}
    sections={"article","main"}
    breaks={"p","li","br","div","h1","h2","h3","section"}
    def __init__(self):
        super().__init__()
        self.scope=[]
        self.skip=[]
        self.in_title=False
        self.chunks=[]
        self.title=[]
    def handle_starttag(self,tag,attrs):
        if self.skip:
            if tag==self.skip[-1]: self.skip.append(tag)
            return
        a=dict(attrs)
        if tag in self.omitted or "hidden" in a or a.get("aria-hidden")=="true":
            if tag not in {"br","img","hr","meta","link","input","source"}: self.skip.append(tag)
            return
        if tag=="title": self.in_title=True
        if tag in self.sections: self.scope.append(tag)
        if self.scope and tag in self.breaks: self.chunks.append(" ")
    def handle_endtag(self,tag):
        if self.skip:
            if tag==self.skip[-1]: self.skip.pop()
            return
        if tag=="title": self.in_title=False
        if self.scope and tag in self.breaks: self.chunks.append(" ")
        if self.scope and self.scope[-1]==tag: self.scope.pop()
    def handle_data(self,text):
        if not self.skip:
            if self.in_title: self.title.append(text)
            elif self.scope: self.chunks.append(text)
    def content(self):
        return " ".join("".join(self.title).split())[:160], " ".join("".join(self.chunks).split())[:12000]

class Provider:
    def __init__(self, search, allowed_hosts, *, reader=read_https):
        self.search=search
        self.allowed_hosts=frozenset(allowed_hosts)
        self._reader=reader
    def read(self,url,*,query,request_id,deadline):
        try:
            page=self._reader(url,deadline=deadline,allowed_hosts=self.allowed_hosts)
        except (ValueError,OSError,LookupError):
            return None
        article=Article()
        article.feed(page.html)
        article.close()
        title,body=article.content()
        if not title or len(body)<16:
            return None
        result=BrowserPage(query,title,page.url,title,"","body_verified",body)
        return Receipt(request_id,url,result,True,True,True)
