"""Explicit response length contracts. Plain chat stays streaming and is never truncated."""
import re
# Only standalone constraints at the boundary, not numbers inside quoted material.
_MAX = re.compile(r"(?:请)?(?:全文|总共|回答|回复|输出|字数|总字数|正文|答案)?"
                  r"(?:不超过|最多|至多|限|控制在)\s*([1-9][0-9]{0,3})\s*(?:个)?字(?:符)?(?:以内|内)?")
_IN = re.compile(r"(?:请)?(?:用|在|限定在)?\s*([1-9][0-9]{0,3})\s*(?:个)?字(?:符)?(?:以内|内)(?:回答|回复|完成)?")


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


_BRIEF = re.compile(
    r"(?:请|尽量)?(?:简洁|简短|简要|简明|扼要|精简)(?:地)?(?:回答|回复|说明|解释|概括|一点|些)?"
    r"|(?:请)?(?:说|写|答)(?:得)?(?:短|简短|简单)(?:一点|点|些)"
)


def prefers_brief(text):
    """A standalone style request sets a soft target, never a hard user limit."""
    if any(c in text for c in ('"', '“', '「', '『', '‘', '`', '《')) or re.search(r"\d\s*个?字",text):
        return False
    parts=re.split(r"[，,。；;！!？?\n]",text.strip().rstrip("。！!？?"))
    return len(parts)>1 and any(_BRIEF.fullmatch(p.strip()) for p in (parts[0],parts[-1]))


def track_brief(stream, eligible, info, stop):
    size=0
    for part in stream:
        size+=len(part)
        yield part
    if size and not stop.is_set() and eligible():
        info.update(targetChars=120,chars=size,withinTarget=size<=120,revised=False)


def instruction(cap):
    return f"\n仅输出所需成品，含标点和空格最多{cap}字符。保留原意、限定条件、必要风险提示，勿添加说明。"


def enforce(stream,cap,eligible,info,stop):
    """A second generation cannot prove equivalence. Never replace the original."""
    if cap is None:
        yield from stream
        return
    answer="".join(stream)
    if stop.is_set():
        return
    if eligible() and answer:
        size=len(answer)
        info.update(maxChars=cap,originalChars=size,revised=False,
                    chars=size,withinLimit=size<=cap)
    yield answer
