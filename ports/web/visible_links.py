"""Host-owned, static same-origin anchor observations, never navigation."""
from html.parser import HTMLParser
import os,re,unicodedata
from urllib.parse import urljoin,urlsplit
from source_receipt import digest
from .static_blocks import VOID,hidden
from .web_session import navigation_source_valid
import public_web as web
import origin_reader


def enabled():
    return os.environ.get("EVA_VISIBLE_LINK_NAVIGATION")=="1"

# Only literal same-origin ordinary HTTPS paths. No account/actions/files/query.
DENIED={"download","downloads","redirect","go","out","login","logout","signin","signout","sign","signup",
        "auth","authentication","authorize","oauth","oauth2","oidc","saml","sso","account","accounts","user","users","profile","profiles","admin","private",
        "personal","session","sessions","token","tokens","credentials","password","payment","payments",
        "billing","checkout","cart","register","delete","remove","edit","update","action","actions",
        "api","graphql","rpc","ajax","manage","settings","preferences","callback"}
HIDDEN_CLASSES={"hidden","hide","d-none","sr-only","visually-hidden","screen-reader-only","offscreen","display-none","visuallyhidden","is-hidden"}
IGNORED={"head","script","style","form","iframe","noscript","template","object","embed","svg","canvas","select","textarea"}


def ordinary_target(page,href):
    if (not href or len(href)>500 or href.startswith(("#","//"))
            or re.search(r"[\x00-\x20\\%?#]",href) or not href.isascii()):return None
    try:
        url=urljoin(page,href);u=urlsplit(url)
        if (url==page or web.normalized(url)!=url or web.truncated_url(url) or u.scheme!="https"
                or u.netloc!=urlsplit(page).netloc or not origin_reader.explicit_public_host(u.hostname)
                or u.query or u.fragment or "//" in u.path
                or not re.fullmatch(r"/[A-Za-z0-9_/-]*(?:\.html?)?/?",u.path)):
            return None
        if DENIED.intersection(part.casefold() for part in re.split(r"[/_.-]+",u.path)):return None
        return url
    except ValueError:return None


class Anchors(HTMLParser):
    def __init__(self,page,guard):
        super().__init__();self.page=page;self.guard=guard;self.frames=[];self.active=None
        self.nodes=0;self.base=False;self.hits=[];self.seen=set()
    def tick(self):
        self.nodes+=1
        if self.nodes%128==0:self.guard()
        if self.nodes>30000 or len(self.frames)>80:raise ValueError("link_structure_bound")
    def handle_starttag(self,tag,attrs):
        self.tick();a=dict(attrs)
        if tag=="base" or (tag=="meta" and (a.get("http-equiv") or "").strip().lower()=="refresh"):self.base=True
        blocked=(bool(self.frames and self.frames[-1][1]) or tag in IGNORED or hidden(tag,a)
                 or bool(HIDDEN_CLASSES.intersection((a.get("class") or "").casefold().split())))
        if tag=="a":
            if self.active is not None:self.active[3]=True # nested/malformed anchors do not supply a title
            elif (not blocked and len(self.hits)<6 and "download" not in a and not any(k.startswith("on") for k in a)
                  and len(set(k for k,_ in attrs))==len(attrs)):
                target=ordinary_target(self.page,a.get("href"))
                if target and target not in self.seen:self.active=[len(self.frames),target,[],False,0]
        elif self.active and not blocked and tag=="br":self.active[2].append(" ")
        if tag not in VOID:self.frames.append((tag,blocked))
    def handle_endtag(self,tag):
        self.tick()
        if tag not in [frame[0] for frame in self.frames]:return
        i=len(self.frames)-1-next(i for i,f in enumerate(reversed(self.frames)) if f[0]==tag)
        if self.active and self.active[0]>=i:
            anchor=self.active;self.active=None
            if tag=="a" and anchor[0]==i and not anchor[3]:
                title=" ".join("".join(anchor[2]).split())
                if (0<len(title)<=160 and not any(unicodedata.category(c) in ("Cc","Cf","Cs") for c in title)):
                    self.seen.add(anchor[1]);self.hits.append(dict(url=anchor[1],title=title,title_sha256=digest(title.encode("utf8"))))
        del self.frames[i:]
    def handle_data(self,data):
        self.tick()
        if self.active and not self.active[3] and not (self.frames and self.frames[-1][1]):
            self.active[4]+=len(data)
            if self.active[4]>1000:self.active[3]=True
            else:self.active[2].append(data)


def observations(page,html,receipt,guard):
    # CSS/JS are not executed; do not claim live visual visibility.
    guard()
    if not enabled() or not navigation_source_valid(page,html,receipt):return []
    try:
        parser=Anchors(page,guard);parser.feed(html);parser.close()
    except (ValueError,UnicodeError):return []
    guard()
    if parser.base:return []
    return [dict(hit,parent_url=page,parent_body_sha256=receipt["digest"]) for hit in parser.hits]
