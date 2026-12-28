"""Read explicit, simple HTML definition pairs; never render or follow links."""
from html.parser import HTMLParser
from source_receipt import digest
from .static_blocks import VOID, StaticBlocks, hidden
from .visible_links import HIDDEN_CLASSES

INLINE = {"span", "b", "strong", "i", "em", "code", "kbd", "samp", "small", "sub", "sup", "abbr", "br"}
BLOCKED = StaticBlocks.ignored | {"head", "iframe", "object", "embed", "svg", "canvas", "select", "textarea"}
ROLES = StaticBlocks.ignored_roles | {"banner", "complementary", "search", "contentinfo"}


class Definitions(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.group = None
        self.results = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        blocked = (len(a)!=len(attrs) or bool(self.stack and self.stack[-1][1]) or tag in BLOCKED or hidden(tag, a)
                   or bool(HIDDEN_CLASSES.intersection((a.get("class") or "").casefold().split()))
                   or (a.get("role") or "").strip().lower() in ROLES)
        depth = len(self.stack)
        g = self.group
        if g is not None:
            if blocked:
                g["bad"] = True
            elif depth == g["depth"] + 1 and tag in ("dt", "dd") and not g["active"]:
                line, col = self.getpos()
                g["active"] = dict(tag=tag, line=line, column=col+1, parts=[])
            elif not g["active"] or tag not in INLINE:
                g["bad"] = True
            elif tag == "br":
                g["active"]["parts"].append(" ")
        elif tag == "dl" and not blocked:
            self.group = dict(depth=depth, bad=False, active=None, fields=[])
        if tag not in VOID:
            self.stack.append((tag, blocked))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        g = self.group
        if self.stack and self.stack[-1][0] == tag:
            depth = len(self.stack) - 1
            if g is not None and depth == g["depth"] + 1 and g["active"] and g["active"]["tag"] == tag:
                item = g["active"]
                value = " ".join("".join(item.pop("parts")).split())
                if not value or len(value) > 400:
                    g["bad"] = True
                item.update(text=value, sha256=digest(value.encode()))
                g["fields"].append(item)
                g["active"] = None
            if g is not None and depth == g["depth"] and tag == "dl":
                fields = g["fields"]
                # 多术语或多释义无法明确配对；整个列表保守拒绝。
                if not g["bad"] and fields and len(fields)%2 == 0 and len(fields)<=64 and all(x["tag"]==("dt" if i%2==0 else "dd") for i,x in enumerate(fields)):
                    self.results.extend(zip(fields[::2], fields[1::2]))
                self.group = None
            self.stack.pop()
        elif g is not None:
            g["bad"] = True
        else:
            # 不修复不完整HTML的层级以免误判可见性。
            self.stack.clear()
            self.stack.append(("invalid", True))

    def handle_data(self, data):
        g = self.group
        if g is not None:
            if g["active"]:
                g["active"]["parts"].append(data)
            elif data.strip():
                g["bad"] = True


def observations(html, terms):
    parser = Definitions()
    parser.feed(html)
    parser.close()
    normalized = tuple(" ".join(t.split()).casefold() for t in terms)
    hits = []
    # 仅明确术语匹配；两段原文分别保留位置和摘要，不拼成伪逐字引文。
    for term, definition in parser.results:
        if term["text"].casefold()!=normalized[0]:
            continue
        if not all(t in definition["text"].casefold() for t in normalized[1:]):
            continue
        text = term["text"] + "\n" + definition["text"]
        hits.append(dict(text=text, sha256=digest(text.encode()), definition_pair=[term, definition]))
    # 重复同名术语不能静默选一个解释。
    return hits if len(hits)==1 else []
