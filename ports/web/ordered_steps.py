"""Conservative HTML ordered-list labels; never infer CSS or nested numbering."""
import re
from html.parser import HTMLParser
from .static_blocks import VOID, hidden
from .definition_records import INLINE, BLOCKED, ROLES
from .visible_links import HIDDEN_CLASSES


class OrderedSteps(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack=[]
        self.group=None
        self.results=[]

    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        blocked=(len(a)!=len(attrs) or bool(self.stack and self.stack[-1][1])
                 or tag in BLOCKED or hidden(tag,a)
                 or bool(HIDDEN_CLASSES.intersection((a.get("class") or "").casefold().split()))
                 or (a.get("role") or "").strip().lower() in ROLES)
        depth=len(self.stack)
        g=self.group
        if g is not None:
            if blocked:
                g["bad"]=True
            elif depth==g["depth"]+1 and tag=="li" and not g["active"]:
                if "value" in a or "style" in a or "class" in a:g["bad"]=True
                line,col=self.getpos()
                g["active"]=dict(line=line,column=col+1,parts=[])
            elif not g["active"] or tag not in INLINE:
                g["bad"]=True
            elif tag=="br":g["active"]["parts"].append(" ")
        elif tag=="ol" and not blocked and not any(t in ("ol","ul","li") for t,_ in self.stack):
            start=a.get("start","1")
            if (not re.fullmatch(r"[1-9][0-9]{0,3}",start or "") or "reversed" in a
                    or a.get("type","1")!="1" or "style" in a or "class" in a):
                return self.stack.append((tag,True))
            self.group=dict(depth=depth,bad=False,active=None,fields=[],start=int(start))
        if tag not in VOID:self.stack.append((tag,blocked))

    def handle_endtag(self,tag):
        if tag in VOID:return
        g=self.group
        if not self.stack or self.stack[-1][0]!=tag:
            if g is not None:g["bad"]=True
            else:self.stack=[("invalid",True)]
            return
        depth=len(self.stack)-1
        if g is not None and tag=="li" and depth==g["depth"]+1 and g["active"]:
            item=g["active"]
            item["text"]=" ".join("".join(item.pop("parts")).split())
            item["number"]=g["start"]+len(g["fields"])
            if not item["text"] or len(item["text"])>590:g["bad"]=True
            g["fields"].append(item)
            g["active"]=None
        if g is not None and tag=="ol" and depth==g["depth"]:
            if not g["bad"] and 0<len(g["fields"])<=64:
                self.results.extend(g["fields"])
            self.group=None
        self.stack.pop()

    def handle_data(self,data):
        if self.group:
            if self.group["active"]:self.group["active"]["parts"].append(data)
            elif data.strip():self.group["bad"]=True


def observations(html):
    parser=OrderedSteps()
    parser.feed(html);parser.close()
    # Only unique full text may bind to the existing normalized excerpt.
    counts={}
    for item in parser.results:
        counts.setdefault(item["text"],[]).append(item)
    return {line:dict(number=items[0]["number"],line=items[0]["line"],column=items[0]["column"])
            for line,items in counts.items() if len(items)==1}
