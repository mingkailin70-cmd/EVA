"""Explicit response length contracts. Plain chat stays streaming and is never truncated."""
import re
# Only standalone constraints at the boundary, not numbers inside quoted material.
_DIGITS = "零一二三四五六七八九"
_COUNT = r"([1-9][0-9]{0,3}|[零一二三四五六七八九两十百千]{1,8})"
_MAX = re.compile(r"(?:请)?(?:全文|总共|回答|回复|输出|字数|总字数|正文|答案)?"
                  r"(?:不超过|最多|至多|限|控制在)\s*" + _COUNT + r"\s*(?:个)?字(?:符)?(?:以内|内)?")
_IN = re.compile(r"(?:请)?(?:用|在|限定在)?\s*" + _COUNT + r"\s*(?:个)?字(?:符)?(?:以内|内)(?:回答|回复|完成)?")


def _count(value):
    if value.isascii():
        return int(value)
    if value=="两":
        return 2
    value=re.sub("两(?=[千百])","二",value)
    # Accept conventional place values only. Do not guess whether 一百二 means 102 or 120.
    match=re.fullmatch(r"(?:([一二三四五六七八九])千)?(?:零?([一二三四五六七八九])百)?"
                       r"(?:零?([一二三四五六七八九]?)十)?(?:零?([一二三四五六七八九]))?",value)
    if not match:
        return None
    parts=[]
    total=0
    skipped=False
    for digit,unit,weight in zip(match.groups(),"千百十 ",(1000,100,10,1)):
        if digit is None:
            skipped=bool(parts)
            continue
        if skipped:
            parts.append("零")
            skipped=False
        digit=digit or "一"
        total+=_DIGITS.index(digit)*weight
        if parts or weight!=10 or digit!="一":
            parts.append(digit)
        parts.append(unit.strip())
    return total if "".join(parts)==value else None


def limit(text):
    text=text.strip().rstrip("。！!？?")
    if "```" in text:
        return None
    # Ignore punctuation and limits inside quoted material, including nested quotes.
    pairs = dict(zip('“「『‘《"`', '”」』’》"`'))
    closing = []
    protected = []
    for char in text:
        if closing and char == closing[-1]:
            closing.pop()
        elif char in pairs:
            if not closing:
                protected.append("■")
            closing.append(pairs[char])
        elif not closing:
            protected.append(char)
    if closing:
        return None
    clauses = re.split(r"[，,。；;！!？?\n]", "".join(protected))
    if len(clauses)<2:
        return None
    values = set()
    for part in (clauses[0],clauses[-1]):
        match = _MAX.fullmatch(part.strip()) or _IN.fullmatch(part.strip())
        if match:
            count=_count(match[1])
            if count is None:
                return None
            values.add(count)
    return values.pop() if len(values)==1 else None


_BRIEF = re.compile(
    r"(?:请|尽量)?(?:简洁|简短|简要|简明|扼要|精简)(?:地)?(?:回答|回复|说明|解释|概括|一点|些)?"
    r"|(?:请)?(?:说|写|答)(?:得)?(?:短|简短|简单)(?:一点|点|些)"
)


def prefers_brief(text):
    """A standalone style request sets a soft target, never a hard user limit."""
    if any(c in text for c in ('"', '“', '「', '『', '‘', '`', '《')) or re.search(_COUNT+r"\s*个?字",text):
        return False
    parts=re.split(r"[，,。；;！!？?\n]",text.strip().rstrip("。！!？?"))
    return len(parts)>1 and any(_BRIEF.fullmatch(p.strip()) for p in (parts[0],parts[-1]))


_CUSTOM = re.compile(
    r"详细|详尽|展开|长文|逐步|逐条|逐项|完整|原文|逐字|全文|原样|翻译|改写|润色|"
    r"撰写|起草|代码|脚本|表格|清单|报告|教程|论文|方案|格式|分段|分点|"
    r"\b(?:json|csv|yaml|markdown|translate|detailed|verbatim)\b|"
    +_COUNT+r"\s*(?:个)?(?:字|词|句|段|项|条|点|页)",re.I)


def answer_style(user, *, automatic, draft, cap, brief):
    """Do not carry an implicit short-answer preference into task follow-ups."""
    if cap is not None or draft:
        return None
    if brief:
        return "requested"
    if (automatic and len(user)<=160 and not _CUSTOM.search(user)
            and not any(c in user for c in ('\n','`','「','“','"','《','『','‘'))):
        return "default"
    return None


SHORT_PREFIX = "@简答:"


def short_body(stream, enabled, info, diagnostics):
    """Strip one optional direct-answer header after routing. Never reparse its body as a tool."""
    pending = ""
    marked = False
    for piece in stream:
        if not piece:
            continue
        if not enabled():
            yield pending + piece
            yield from stream
            return
        if not marked:
            pending += piece
            if SHORT_PREFIX.startswith(pending) and pending != SHORT_PREFIX:
                continue
            if not pending.startswith(SHORT_PREFIX):
                yield pending
                yield from stream
                return
            piece = pending[len(SHORT_PREFIX):]
            pending = ""
            marked = True
        piece = piece.lstrip()
        if piece:
            info["shortHeader"] = True
            yield piece
            yield from stream
            return
    if marked:
        diagnostics["failure"] = "empty_short_answer"
        yield "没有收到完整答复，请重新提问。"
    elif pending:
        yield pending


def style_instruction(style):
    # Keep model-facing policy out of verbatim user text and tool arguments.
    if style=="default":
        return f"\n直答格式：{SHORT_PREFIX}结论和必要条件，最多120字，一段写完。工具提议不得加此前缀。"
    if style=="requested":
        return f"\n直答请用一段话，格式：{SHORT_PREFIX}正文，尽量120字内，保留必要条件和风险。工具提议不得加此前缀。"
    return ""


def track_brief(stream, eligible, info, stop, style="requested"):
    size=0
    for part in stream:
        size+=len(part)
        yield part
    if size and not stop.is_set() and eligible():
        info.update(style=style,targetChars=120,chars=size,withinTarget=size<=120,revised=False)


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
