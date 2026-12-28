"""静态摘录过滤：只识别明确隐藏标志，不声称网页渲染可见性。"""
from html.parser import HTMLParser
import re


VOID={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
HIDDEN_STYLE=re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|content-visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?)\s*(?:!\s*important)?\s*(?:;|$)",re.I)


def hidden(tag,attrs):
    # CSS 注释可以出现在属性、冒号或值之间，先识别明确隐藏声明。
    style=re.sub(r"/\*.*?\*/", " ", attrs.get("style") or "", flags=re.S)
    return ("hidden" in attrs or "inert" in attrs
            or (attrs.get("aria-hidden") or "").strip().lower()=="true"
            or HIDDEN_STYLE.search(style) is not None
            or tag in ("details","dialog") and "open" not in attrs)


class StaticBlocks(HTMLParser):
    # 无CSS布局和脚本执行；遇到明确隐藏子树只保留此前连续原文。
    ignored={"script","style","nav","header","footer","form","aside","noscript","template"}
    ignored_roles={"navigation"}
    tags=set()
    def __init__(self):
        super().__init__()
        self.skip=[]
        self.parts=[]
        self.active=None

    def emit(self,tag,line):
        raise NotImplementedError()

    def flush(self):
        line=" ".join("".join(self.parts).split())
        if self.active and line:self.emit(self.active,line)
        self.parts=[]
        self.active=None

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if self.skip:
            # 追踪完整隐藏子树，嵌套同名标签及void元素不能提前结束跳过。
            if tag not in VOID:self.skip.append(tag)
            return
        if tag in self.ignored or hidden(tag,attrs) or (attrs.get("role") or "").strip().lower() in self.ignored_roles:
            self.flush()
            if tag not in VOID:self.skip.append(tag)
        elif tag in self.tags:
            self.flush()
            self.active=tag
        elif self.active and tag=="br":
            self.parts.append(" ")

    def handle_endtag(self,tag):
        if self.skip:
            if tag in self.skip:
                # 合法HTML容许省略li/p结束标签；仅匹配已进入的隐藏祖先。
                del self.skip[len(self.skip)-1-self.skip[::-1].index(tag):]
        elif self.active==tag:self.flush()

    def handle_data(self,data):
        if self.active and not self.skip:self.parts.append(data)
