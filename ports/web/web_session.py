"""Host-owned, read-only web session over EVA V1.13.1 public_web.
Do not expose prepare/confirm directly to an untrusted planner."""
import threading,time,secrets,re
from .static_blocks import StaticBlocks
from urllib.parse import urlsplit,urljoin,quote
from html.parser import HTMLParser
import public_web as web
import source_receipt as provenance

class TextBlocks(StaticBlocks):
    """只读静态段落；不把明确隐藏的节点作为正文证据。"""
    ignored=StaticBlocks.ignored|{"head"}
    # 只过滤明确的非正文ARIA地标，不猜测页面CSS或类名。
    ignored_roles=StaticBlocks.ignored_roles|{"banner","complementary","search","contentinfo"}
    tags={"p","dd","li"}
    def __init__(self):
        super().__init__()
        self.lines=[]

    def emit(self,tag,line):
        self.lines.append(line)


def checked(url):
    u=web.normalized(url)
    if not u or web.truncated_url(u) or not u.isascii() or urlsplit(u).query or not web.readable(urlsplit(u).hostname):
        raise ValueError("unsupported_public_url")
    return u

class NavigationLinks(HTMLParser):
    """同源候选只用于界面提示，不授权读取，也不返回网页指令。"""
    def __init__(self, url, explicit_host=None):
        super().__init__()
        self.url, self.links, self.base = url, [], False
        self.explicit_host = explicit_host

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "base" or (tag=="meta" and (fields.get("http-equiv") or "").lower()=="refresh"):
            self.base = True
        href = fields.get("href")
        if (tag != "a" or not href or len(self.links) >= 6 or "download" in fields
                or any(k.startswith("on") for k in fields)
                or href.startswith(("#", "//")) or re.search(r"[\x00-\x20\\%?#]", href)):
            return
        try:
            target = urljoin(self.url, href)
            u = urlsplit(target)
            if self.explicit_host is not None:
                import origin_reader
                if (web.normalized(target)!=target or u.hostname!=self.explicit_host
                        or not origin_reader.explicit_public_host(u.hostname) or u.hostname in web.READERS
                        or web.truncated_url(target)):
                    return
            elif target != checked(target):
                return
            if (u.netloc != urlsplit(self.url).netloc
                    or target == self.url or target in self.links
                    or not re.fullmatch(r"/[A-Za-z0-9_/-]+(?:\.html?)?/?", u.path)
                    or re.search(r"(?:^|/)(?:download[s]?|redirect|go|out|login|logout|signin|signout)(?:/|$)", u.path, re.I)):
                return
            self.links.append(target)
        except ValueError:
            return


def navigation_source_valid(url, html, receipt):
    if (receipt.get("trust") != "origin_tls" or receipt.get("url") != url
            or receipt.get("redirects") != 0
            or not provenance.valid(dict(receipt, trust="unverified_proxy"),url,"article")
            or provenance.digest(html.encode()) != receipt.get("digest")):
        return False
    # 拒绝挑战页、错误页和未校验的正文，避免把异常页面当作导航依据。
    from .unknown_reader import ChallengeArticle
    article = ChallengeArticle()
    article.feed(html); article.close()
    title = next((value for tag,value in article.blocks if tag=="title"),"")
    if (article.challenge or not title or re.search(r"404|403|500|not found|error|unavailable|captcha|access denied|just a moment|sign[ -]?in|log[ -]?in|登录|验证|错误",title,re.I)):
        return False
    return True


def navigation_candidates(url, html, receipt, *, explicit_host=None):
    if not navigation_source_valid(url,html,receipt):return []
    parser = NavigationLinks(url,explicit_host)
    parser.feed(html); parser.close()
    return [] if parser.base else parser.links


class WebTools:
    def __init__(self):
        self._lock=threading.Lock();self._sessions={}
    def prepare(self,owner,queries=(),urls=()):
        if not isinstance(owner,str) or not owner or len(queries)>3 or len(urls)>4:raise ValueError("scope")
        queries=tuple(' '.join(x.split()) for x in queries)
        if any(not 2<=len(x)<=100 for x in queries) or not (queries or urls):raise ValueError("query")
        urls=tuple(checked(x) for x in urls)
        key=secrets.token_urlsafe(24)
        ticket={"id":key,"engine":"Bing","queries":list(queries),"urls":list(urls),"max_reads":4,"seconds":115}
        with self._lock:
            for k,j in list(self._sessions.items()):
                if j['end']<=time.monotonic():del self._sessions[k]
            if len(self._sessions)>=16:raise ValueError("capacity")
            self._sessions[key]={'owner':owner,'ticket':ticket.copy(),'route':web.network(),'end':time.monotonic()+60,'active':False,'busy':False,'queries':set(),'reads':0,'links':dict((secrets.token_urlsafe(12),x) for x in urls),'events':[],'origins':{},'pages':{},'passage_misses':{},'visual_attempts':set()}
            self._sessions[key]['ticket']['queries']=list(queries)
            self._sessions[key]['ticket']['urls']=list(urls)
        return ticket
    def confirm(self,owner,ticket):
        with self._lock:
            j=self._sessions.get(ticket.get('id'))
            if not j or j['owner']!=owner or j['ticket']!=ticket or j['active'] or j['end']<=time.monotonic():raise PermissionError("invalid_confirmation")
            if j['route']!=web.network():
                # 只在真实指纹不同时标记切网，原未发送票据立即作废。
                del self._sessions[ticket['id']]
                raise PermissionError("network_changed_reconfirm")
            j['active']=True;j['end']=time.monotonic()+115
            j['origins'].update({token:{'kind':'explicit_url','url':url} for token,url in j['links'].items()})
            return {"id":ticket['id'],"links":dict(j['links'])}
    def cancel(self,owner,key):
        with self._lock:
            j=self._sessions.get(key)
            if not j or j['owner']!=owner:raise PermissionError("invalid_session")
            self._sessions.pop(key)
            cancel_file=j.get('cancel_file')
        if cancel_file:
            try:cancel_file.write_text('cancel',encoding='utf8')
            except OSError:pass
        return {"state":"cancelled"}
    def _begin(self,owner,key):
        with self._lock:
            j=self._sessions.get(key)
            if not j or j['owner']!=owner or not j['active'] or j['busy']:raise PermissionError("invalid_session")
            j['busy']=True
        def guard():
            with self._lock:
                if self._sessions.get(key) is not j or j['end']<=time.monotonic():raise PermissionError("cancelled_or_expired")
            if j['route']!=web.network():
                self.cancel(owner,key)
                raise OSError("network_changed_reconfirm")
        return j,guard
    def _finish(self,owner,key,j,guard,result):
        guard()
        with self._lock:
            if self._sessions.get(key) is not j or j['end']<=time.monotonic():raise PermissionError("cancelled_or_expired")
            return result
    def extend_query(self,owner,key,query):
        """仅可信宿主在第二轮新词明确确认后调用，不发网络。"""
        j,g=self._begin(owner,key)
        try:
            g()
            approved=j["ticket"]["queries"]
            if (type(query) is not str or not 2<=len(query)<=100 or query!=" ".join(query.split())
                    or "://" in query or len(approved)!=1 or set(approved)!=j["queries"] or query in approved):
                raise PermissionError("followup_query_scope")
            approved.append(query)
            return self._finish(owner,key,j,g,dict(approved=True))
        finally:
            with self._lock:j["busy"]=False

    def search(self,owner,key,query):
        j,g=self._begin(owner,key)
        try:
            g()
            if query not in j['ticket']['queries'] or query in j['queries']:raise PermissionError("unapproved_or_used_query")
            j['queries'].add(query)
            before=len(j['events']);hits=web.find(query,'Bing',j['route'],g,j['events'])
            expected=web.ENGINES['Bing']+quote(query,safe='')
            if len(j['events'])!=before+1 or not provenance.valid(j['events'][-1],expected,'search'):raise OSError('invalid_search_receipt')
            receipt=j['events'][-1].copy()
            out=[]
            for hit in hits:
                item={k:hit[k] for k in ('title','url','host')}
                if hit['readable']:
                    try:u=checked(hit['url'])
                    except ValueError:pass
                    else:
                        token=secrets.token_urlsafe(12);j['links'][token]=u;item['link']=token;j['origins'][token]={'kind':'bing_candidate','query':query,'search_sha256':receipt['digest'],'url':u}
                out.append(item)
            return self._finish(owner,key,j,g,{"hits":out,"receipt":receipt,"trust":"unverified_proxy","sources":[]})
        finally:
            with self._lock:j['busy']=False
    def read(self,owner,key,link,*,verify_origin=False):
        j,g=self._begin(owner,key)
        try:
            g()
            if link not in j['links'] or j['reads']>=4:raise PermissionError("scope_or_budget")
            url=checked(j['links'].pop(link)); origin=j['origins'].pop(link); j['reads']+=1
            start=len(j['events'])
            if verify_origin:
                if origin != {"kind":"explicit_url","url":url}:raise PermissionError()
                import origin_reader
                html,e=origin_reader.read(url,j["route"],g)
                if e["url"]!=url or e["trust"]!="origin_tls":raise OSError("wrong_origin")
                j["events"].append(e)
            else:
                html=web.fetch(url,j['route'],g,j['events'])
                if len(j['events'])!=start+1:raise OSError("missing_receipt")
                e=j['events'][-1];e['phase']='article'
                if not provenance.valid(e,url,'article'):raise OSError("invalid_receipt")
            article=web.Article();article.feed(html)
            title=next((s for tag,s in article.blocks if tag=='title'),'')
            if not title or re.search(r'captcha|access denied|just a moment|sign in|人机验证|安全验证|百度验证|登录',title,re.I):raise OSError("blocked_page")
            page_id=secrets.token_urlsafe(12);j['pages'][page_id]=(url,html,e.copy())
            return self._finish(owner,key,j,g,dict(page_id=page_id,url=url,receipt=e.copy(),
                                                 origin=origin,sources=[],trust=e['trust']))
        finally:
            with self._lock:j['busy']=False
    def passages(self,owner,key,page_id,terms,*,include_navigation=False):
        j,g=self._begin(owner,key)
        try:
            g()
            if page_id not in j['pages'] or not 1<=len(terms)<=4 or any(not isinstance(x,str) or not 1<=len(x)<=60 for x in terms):raise PermissionError("unknown_page_or_terms")
            url,html,e=j['pages'][page_id]
            a=TextBlocks();a.feed(html);a.flush()
            hits=[]
            # 只摘取命中段落，不拼接菜单、页标题或相邻段落。
            for line in sorted(dict.fromkeys(a.lines),key=lambda t: -min(len(t),160)):
                if len(line)<20 or line.lower().startswith("source code:"):continue
                match=re.search(re.escape(terms[0]),line,re.I)
                if not match:continue
                start=max(0,match.start()-180)
                piece=line[start:start+590]
                if all(x.casefold() in piece.casefold() for x in terms):
                    hits.append({"text":piece,"sha256":provenance.digest(piece.encode())})
                if len(hits)>=4:break
            if hits:j["passage_misses"].pop(page_id,None)
            else:j["passage_misses"][page_id]=tuple(terms)
            meta = None
            if hits and e["trust"] == "origin_tls":
                from .origin_summary import editorial_source
                meta = editorial_source(url, html, e["digest"])
            result={"editorial":meta,"url":url,"page_id":page_id,"body_sha256":e['digest'],"passages":hits,"trust":e["trust"],"sources":[]}
            if include_navigation:result["navigation"]=navigation_candidates(url,html,e)
            return self._finish(owner,key,j,g,result)
        finally:
            with self._lock:j['busy']=False

    def observe_visual(self,owner,key,page_id,terms,scope_guard):
        """仅宿主明确授权同次原页且正文未命中时，离线截图+本机OCR。"""
        import background_view
        j,g=self._begin(owner,key)
        def guard():
            g();scope_guard()
        try:
            guard()
            if (page_id not in j["pages"] or j["passage_misses"].get(page_id)!=tuple(terms)
                    or page_id in j["visual_attempts"]):
                raise PermissionError("visual_scope_or_replay")
            j["visual_attempts"].add(page_id)
            url,html,e=j["pages"][page_id]
            result=background_view.observe(html,terms,guard)
            result.update(url=url,body_sha256=e["digest"])
            return self._finish(owner,key,j,g,result)
        finally:
            with self._lock:j["busy"]=False
