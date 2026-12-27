"""Exact static h1-h6 section, normalized paragraph slices and HTML tag positions."""
from html.parser import HTMLParser
import os,unicodedata
from source_receipt import digest
from .static_blocks import VOID,hidden
from .web_session import navigation_source_valid
from .visible_links import HIDDEN_CLASSES

HEADINGS={"h1","h2","h3","h4","h5","h6"}
IGNORED={"head","script","style","nav","header","footer","form","aside","noscript","template","iframe","object","embed","svg","canvas","table","select","textarea"}
INLINE={"a","span","strong","em","b","i","code","kbd","samp","small","mark","sub","sup","br","abbr","cite","q","time"}
CONTAINERS={"main","article","section"}


def enabled():
    return os.environ.get("EVA_STATIC_SECTION_READ")=="1"


def selector(term):
    if type(term) is not str or not term.startswith("section:") or not 9<=len(term)<=60:return None
    title=term[8:]
    if title!=" ".join(title.split()) or not title or any(unicodedata.category(c) in ("Cc","Cf","Cs") for c in title):return None
    return title


class SectionBlocks(HTMLParser):
    def __init__(self,guard):
        super().__init__();self.guard=guard;self.frames=[];self.active=None;self.events=[];self.nodes=0;self.redirect=False
    def tick(self):
        self.nodes+=1
        if self.nodes%128==0:self.guard()
        if self.nodes>30000 or len(self.frames)>80:raise ValueError("section_structure_bound")
    def mark(self,event):
        if len(self.events)>=3000:raise ValueError("section_event_bound")
        self.events.append(event)
    def handle_starttag(self,tag,attrs):
        self.tick();a=dict(attrs)
        if tag=="base" or (tag=="meta" and (a.get("http-equiv") or "").strip().lower()=="refresh"):self.redirect=True
        blocked=(bool(self.frames and self.frames[-1][1]) or tag in IGNORED or hidden(tag,a)
                 or bool(HIDDEN_CLASSES.intersection((a.get("class") or "").casefold().split()))
                 or (a.get("role") or "").strip().lower()=="navigation")
        if tag in HEADINGS or tag=="p":
            if self.active:raise ValueError("section_overlapping_blocks")
            if blocked:self.mark(("boundary",None) if tag in HEADINGS else ("omitted",None))
            else:
                line,col=self.getpos();self.active=dict(tag=tag,index=len(self.frames),line=line,column=col+1,parts=[],size=0,bad=False)
        elif self.active:
            if blocked or tag not in INLINE:self.active["bad"]=True
            elif tag=="br":self.active["parts"].append(" ")
        if tag not in VOID:self.frames.append((tag,blocked))
    def handle_endtag(self,tag):
        self.tick()
        if tag not in [frame[0] for frame in self.frames]:return
        i=len(self.frames)-1-next(i for i,f in enumerate(reversed(self.frames)) if f[0]==tag)
        if self.active and self.active["index"]>=i:
            block=self.active;self.active=None
            if block["index"]!=i or block["tag"]!=tag:raise ValueError("section_implicit_block_close")
            text=" ".join("".join(block["parts"]).split())
            good=(not block["bad"] and 0<len(text)<=(160 if tag in HEADINGS else 4096)
                  and not any(unicodedata.category(c) in ("Cc","Cf","Cs") for c in text))
            field=dict(text=text,tag=tag,line=block["line"],column=block["column"],sha256=digest(text.encode("utf8"))) if good else None
            self.mark(("heading",field) if tag in HEADINGS and good else ("boundary",None) if tag in HEADINGS else ("paragraph",field) if good else ("omitted",None))
        if tag in CONTAINERS:self.mark(("boundary",None))
        del self.frames[i:]
    def handle_data(self,data):
        self.tick()
        if self.active and not self.active["bad"] and not (self.frames and self.frames[-1][1]):
            self.active["size"]+=len(data)
            if self.active["size"]>8192:self.active["bad"]=True
            else:self.active["parts"].append(data)


def observe(url,html,receipt,term,guard):
    guard();title=selector(term)
    if not enabled() or title is None:raise PermissionError("section_scope")
    def unavailable(state):return dict(section_selector=title,section_state=state,passages=[])
    if not navigation_source_valid(url,html,receipt) or receipt.get("bytes")!=len(html.encode("utf8")):
        return unavailable("source_unverified")
    try:
        parser=SectionBlocks(guard);parser.feed(html);parser.close()
        if parser.active or parser.redirect:return unavailable("structure_unverified")
    except (ValueError,UnicodeError):return unavailable("structure_unverified")
    guard()
    indices=[i for i,(kind,item) in enumerate(parser.events) if kind=="heading" and item["text"]==title]
    if len(indices)!=1:return unavailable("ambiguous_heading" if indices else "heading_not_found")
    heading=parser.events[indices[0]][1];hits=[];total=omitted=0
    # Only explicit paragraphs up to the next heading or structural container end, not sub-sections.
    for kind,field in parser.events[indices[0]+1:]:
        if kind in ("heading","boundary"):break
        if kind=="omitted":omitted+=1;continue
        if kind!="paragraph":continue
        total+=1
        if len(hits)>=12:continue
        text=field["text"];piece=text[:590]
        hit=dict(text=piece,sha256=digest(piece.encode("utf8")),section_paragraph=total,source_line=field["line"],source_column=field["column"])
        if piece!=text:hit.update(paragraph_sha256=field["sha256"],start=1,end=len(piece))
        hits.append(hit)
    guard()
    return dict(section_selector=title,section_state="observed",section_heading=heading,
                section_total=total,section_omitted=omitted,passages=hits)
