"""EVA v0.3 memory proposals: bounded local suggestions, never writes memory."""
from dataclasses import dataclass
import json
import re

MAX_SOURCE = 1200
MAX_RESPONSE = 2400
KINDS = {"preference", "goal", "constraint", "hypothesis"}
CUE = {
    "preference": r"喜欢|偏好|偏爱|习惯|不爱",
    "goal": r"想|打算|准备|计划|目标",
    "constraint": r"没(?:有)?太多时间|时间(?:少|有限)|预算|只能|不能|受限|不方便",
}
HARD_BLOCK = re.compile(
    r"密码|口令|密钥|验证码|身份证|银行卡|病历|诊断|药方|"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)\d{11,}(?!\d)",
    re.I,
)
# Entire-message veto is conservative. Never pass explicit no-memory requests into extraction.
NO_SAVE = re.compile(r"(别|不要|不许|不用|禁止|无需|不想).{0,8}(记|保存|留存)|仅.{0,4}本次", re.S)
UNCERTAIN = re.compile(
    r"例如|假设|如果|比方|要是|并不|没想|不再|不太喜欢|不喜欢|讨厌|不想|以前喜欢|[“”「」『』《》]|(?:朋友|同事|客户|同学)(?:说|喜欢|想|告诉)"
)

@dataclass(frozen=True)
class Proposal:
    kind: str
    evidence: str
    text: str
    expires_in_days: int | None
    needs_confirmation: bool = True
    eligible_for_profile: bool = False


def source_allowed(text: str, *, origin: str, opted_in: bool) -> bool:
    return (
        opted_in and origin == "local_user" and isinstance(text, str)
        and 0 < len(text) <= MAX_SOURCE
        and not (HARD_BLOCK.search(text) or NO_SAVE.search(text) or UNCERTAIN.search(text))
    )


def make_input(text: str, *, origin: str, opted_in: bool) -> str | None:
    if not source_allowed(text, origin=origin, opted_in=opted_in):
        return None
    return json.dumps({"user_text": text}, ensure_ascii=False)


def assess(text: str, output: str, *, origin: str, opted_in: bool) -> tuple[list[Proposal], str]:
    """只返回核验后的建议和固定原因，不记录模型正文或用户原话。"""
    if not source_allowed(text, origin=origin, opted_in=opted_in):
        return [], "source_blocked"
    if not isinstance(output, str) or len(output) > MAX_RESPONSE:
        return [], "format_invalid"
    raw = output.strip()
    fence = re.fullmatch(r"\x60{3}(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n\x60{3}", raw, re.I)
    if fence:
        raw = fence[1].strip()
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        return [], "format_invalid"
    if not isinstance(body, list) or len(body) > 5:
        return [], "format_invalid"
    if not body:
        return [], "empty_array"
    found, seen = [], set()
    for row in body:
        if not isinstance(row, dict) or set(row) != {"kind", "evidence", "summary"}:
            continue
        kind, evidence, summary = row["kind"], row["evidence"], row["summary"]
        if not all(isinstance(x, str) for x in (kind, evidence, summary)):
            continue
        evidence, summary = evidence.strip(), summary.strip()
        if kind not in KINDS or not 3 <= len(evidence) <= 100 or evidence not in text:
            continue
        if HARD_BLOCK.search(evidence) or HARD_BLOCK.search(summary):
            continue
        if kind != "hypothesis":
            # First-person full clause only: a model must not crop away a qualifier or
            # transform a third-party quote into the user's own long-term fact.
            clauses={x.strip() for x in re.split(r"[。！？；;!?\n]+",text) if x.strip()}
            if evidence not in clauses or not evidence.startswith("我") or _EXTRA_VETO.search(evidence) or not re.search(CUE[kind], evidence):
                continue
        if kind == "hypothesis" and not 3 <= len(summary) <= 100:
            continue
        if evidence in seen:
            continue
        seen.add(evidence)
        # Only exact user wording can become a confirmable fact. Inferences are display-only.
        found.append(Proposal(kind, evidence, summary if kind == "hypothesis" else evidence,
                              30 if kind in {"goal", "constraint"} else None,
                              eligible_for_profile=kind != "hypothesis"))
    return found, "model_accepted" if found else "no_valid_evidence"


# 裸露第一人称偏好才允许逐字生成一条待确认建议。永远不推断他人或扩写内容。
_LITERAL = re.compile(
    r"(我(?:明确|就|一直|平时)?(?:特别|很|真)?(?:喜欢|偏好|偏爱)"
    r"[\u3400-\u9fffA-Za-z0-9· -]{2,24})(?:[。！!]?|。请只回复(?:收到|好)。?)"
)
_EXTRA_VETO = re.compile(r"不是|并非|曾经|以前|只是举例|开玩笑|演示|假装|他人|别人|别人说|不要|并没有|还是|或者|为了|因为|忘记|删除|记住|保存|好像|可能|不确定")

def literal_preference(text: str, *, origin: str, opted_in: bool) -> list[Proposal]:
    if not source_allowed(text, origin=origin, opted_in=opted_in):
        return []
    match = _LITERAL.fullmatch(text.strip())
    if not match or _EXTRA_VETO.search(match[1]):
        return []
    quote = match[1].rstrip()
    return [Proposal("preference", quote, quote, None, eligible_for_profile=True)]


def validate(text: str, output: str, *, origin: str, opted_in: bool) -> list[Proposal]:
    return assess(text, output, origin=origin, opted_in=opted_in)[0]

