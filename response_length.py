"""Explicit response length contracts. Plain chat stays streaming and is never truncated."""
import re
from eva_queue import Busy
from planner_route import TokenLimit

# Only standalone constraints at the boundary, not numbers inside quoted material.
_MAX = re.compile(r"(?:请)?(?:全文|总共|回答|回复|输出|字数|总字数|正文|答案)?"
                  r"(?:不超过|最多|至多|限|控制在)\s*([1-9][0-9]{0,3})\s*(?:个)?字(?:符)?(?:以内|内)?")
_IN = re.compile(r"(?:请)?(?:用|在|限定在)?\s*([1-9][0-9]{0,3})\s*(?:个)?字(?:符)?(?:以内|内)(?:回答|回复|完成)?")
_NUM = re.compile(
    r"(?:[+＋−-]|负)?[0-9]+(?:[.,:/：][0-9]+)*"
    r"(?:\s*(?:%|％|℃|°[CF]|毫秒|秒钟?|分钟|小时|天|周|个月|年|月|日|时|分|万人|人|万元|元|"
    r"公里|千米|厘米|毫米|米|公斤|千克|毫克|克|毫升|升|[a-zA-Z]+))?"
)


def quantities(text):
    """Keep sign, sequence, repetitions and common units, including compound times."""
    return [re.sub(r"\s+", "", m[0]) for m in _NUM.finditer(text)]


def limit(text):
    text=text.strip().rstrip("。！!？?")
    if "```" in text:
        return None
    protected=re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"|《[^》]*》', "■",text)
    if any(sym in protected for sym in ('「','“','"', '《')):
        return None
    clauses = re.split(r"[，,。；;！!？?\n]",protected)
    if len(clauses)<2:
        return None
    values = set()
    for part in (clauses[0],clauses[-1]):
        match = _MAX.fullmatch(part.strip()) or _IN.fullmatch(part.strip())
        if match:
            values.add(int(match[1]))
    return values.pop() if len(values)==1 else None


def instruction(cap):
    return f"\n仅输出所需成品，含标点和空格最多{cap}字符。保留原意、限定条件、必要风险提示，勿添加说明。"


def enforce(stream,cap,retry,eligible,info,stop):
    if cap is None:
        yield from stream
        return
    first="".join(stream).strip()
    if stop.is_set() or not eligible() or not first:
        yield first
        return
    info.update(maxChars=cap,originalChars=len(first),revised=False)
    if len(first)>cap:
        try:
            candidate="".join(retry(first)).strip()
        except (Busy,TokenLimit,RuntimeError):
            candidate=""
        if stop.is_set():
            return
        if (candidate and len(candidate)<=cap and "@EVA:" not in candidate
                and quantities(first)==quantities(candidate)):
            first=candidate
            info["revised"]=True
    info.update(chars=len(first),withinLimit=len(first)<=cap)
    yield first
