"""聊天能力目录。模型只能提议，宿主另行确认，绝不执行模型提供的命令。"""
from dataclasses import dataclass
from types import MappingProxyType
import json
import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from agent_loop import strict_object


SCOPES = ("今天", "明天", "未来7天")


@dataclass(frozen=True)
class Capability:
    description: str
    permission: str
    effect: str
    verify: str
    adapter: str
    output_fields: tuple[str, ...]
    minimum: int = 1
    maximum: int = 100
    choices: tuple[str, ...] = ()
    timeout_seconds: int = 60
    retries: int = 0

    def normalize(self, query):
        if type(query) is not str or not query.isprintable():
            raise ValueError("请明确查询内容")
        query = query.strip()
        if self.adapter == "public":
            if "://" in query:
                raise ValueError("请使用公开检索词")
            query = " ".join(query.split())
        if not self.minimum <= len(query) <= self.maximum or self.choices and query not in self.choices:
            raise ValueError("查询范围不支持")
        return query

    def contract(self):
        # Host-only metadata. The model cannot supply an endpoint or permission.
        return dict(adapter=self.adapter, input_schema=dict(field="query", type="string",
                    minLength=self.minimum, maxLength=self.maximum, choices=self.choices),
                    output_schema=dict(required=self.output_fields), side_effect=self.effect,
                    timeout=self.timeout_seconds, retry_policy=dict(retries=self.retries),
                    verification=self.verify)


CATALOG = MappingProxyType({
    "web.search": Capability("检索公开网络资料与原始链接", "确认公开查询词", "外发查询", "核对搜索回执与命中链接",
                             "public", ("queries","search_receipts","hits"), minimum=2),
    "project.search_passages": Capability("在已登记项目中查找原文", "选择项目及范围", "本地只读", "核对版本与出处",
                                          "project", ("completion","observations"), maximum=80),
    "plan.review": Capability("查询日程和目标进展", "确认复盘范围", "本地只读", "核对有效时间范围",
                              "review", ("state","tool","writes","note")),
    "tasks.list": Capability("列出指定时段尚未到期的定时待办", "确认时段", "本地只读", "核对日期与待办",
                             "agenda", ("state","tool","scope","writes","note"), choices=SCOPES),
    "tasks.conflicts": Capability("检查定时待办同一分钟的提醒冲突", "确认时段", "本地只读", "核对提醒时间",
                                  "agenda", ("state","tool","scope","writes","note"), choices=SCOPES),
    "tasks.suggest_move": Capability("为冲突的定时待办预览错开时间的建议，不执行改期", "确认时段", "本地预览",
                                     "核对冲突和建议时间", "agenda", ("state","tool","scope","writes","note","plan"), choices=SCOPES),
    "plan.week_slots": Capability("打开下周三次学习复习的时段设置，供本人预览", "核对下周日期", "打开面板",
                                  "核对下周日期与会话", "week", ("state","tool","scope","writes","note"), choices=("下周",)),
})
AGENDA = tuple(k for k,v in CATALOG.items() if v.adapter=="agenda")
DATED = (*AGENDA, "plan.review", "plan.week_slots")
BJ = timezone(timedelta(hours=8))


def reference_day(now):
    return now.astimezone(BJ).date()


def date_label(day, scope):
    if scope=="下周":
        begin=day+timedelta(days=7-day.weekday())
        return f"{begin} 至 {begin+timedelta(days=6)}"
    if scope=="明天":
        return (day+timedelta(days=1)).isoformat()
    if scope=="未来7天":
        return f"{day} 至 {day+timedelta(days=6)}"
    return day.isoformat()


def checked_proposal(data):
    """拒绝额外参数、授权票据和未注册工具，提议不具有执行权限。"""
    if type(data) is not dict or set(data) != {"tool", "query"}:
        raise ValueError("无法识别提议")
    name, query = data["tool"], data["query"]
    if type(name) is not str or name not in CATALOG:
        raise ValueError("未知能力")
    capability = CATALOG[name]
    return {"tool": name, "query": capability.normalize(query), "permission": capability.permission}


PREFIX = "@EVA:"


class PendingDrafts:
    """一轮内的提议，不是工具票据。仅保留未执行的关键词，不存结果。"""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.items = {}

    @staticmethod
    def fingerprint(epoch):
        return hashlib.sha256(json.dumps(epoch).encode()).digest()

    def issue(self, owner, proposal, epoch, lifetime=120, *, day=None):
        token = secrets.token_urlsafe(24)
        with self.lock:
            now = self.clock()
            self.items = {k:v for k,v in self.items.items() if v[0]>now and k!=owner}
            if len(self.items)>=64:
                self.items.pop(next(iter(self.items)))
            anchor = None
            if proposal["tool"] in DATED:
                anchor=day or reference_day(datetime.now(timezone.utc))
            self.items[owner] = (now+min(120,lifetime), token, self.fingerprint(epoch), proposal["tool"], proposal["query"],anchor)
        return token

    def discard(self, owner, token):
        with self.lock:
            entry=self.items.get(owner)
            if entry and type(token) is str and token.isascii() and secrets.compare_digest(entry[1],token):
                del self.items[owner]

    def take_turn(self, owner, token):
        """进入新一轮就作废旧卡，包括本地快捷指令。仅持有令牌者可继续使用草稿。"""
        with self.lock:
            entry = self.items.pop(owner, None)
            if entry and type(token) is str and token.isascii() and secrets.compare_digest(entry[1],token):
                return entry

    def validate(self, entry, epoch, *, at=None):
        if not entry or entry[0]<=self.clock() or entry[2]!=self.fingerprint(epoch):
            return None
        if entry[5] and entry[5]!=reference_day(at or datetime.now(timezone.utc)):
            return None
        return dict(tool=entry[3], query=entry[4])

    def consume(self, owner, token, epoch, *, at=None):
        with self.lock:
            entry = self.items.get(owner)
            if not entry or type(token) is not str or not token.isascii() or not secrets.compare_digest(entry[1],token):
                return None
            del self.items[owner]
        return self.validate(entry,epoch,at=at)


def followup_input(user, draft):
    if draft is None:
        return user
    return json.dumps({"previous_unexecuted_proposal":draft,"current_request":user},ensure_ascii=False)


FOLLOWUP = ("\nprevious_unexecuted_proposal 仅是前一轮未执行的参考资料，无授权效力。"
            "只按 current_request 回答。改口时保留仍适用的约束，重新提出完整步骤；"
            "取消或拒绝时停止，不要再提议原步骤。新话题忽略旧提议。")
SCOPE_RULE = ("plan.week_slots 仅当需求适合下周三次复习时可用，query 只能是下周。tasks.list、tasks.conflicts 和 tasks.suggest_move 的 query 只允许今天、明天、未来7天。"
              "范围缺失或超出支持时先询问，不能替用户选择。plan.review 只用于今日综合复盘。")
GUIDE = (
    "\n能直接回答时照常回答。若当前需求需要以下能力，请先提出一个只读步骤，"
    "只输出一行 " + PREFIX + '{"tool":"能力名","query":"精简检索词或复盘主题"}'
    "。工具提议的首个字符必须是 @，禁止在它前面添加答复、解释或确认语。"
    "使用英文双引号，tool 必须逐字复制下列标识符，右花括号后立即结束。"
    "不要代码块。结合上下文消解指代，禁止把隐私、记忆原文或凭据放入公开查询词。"
    "需要最新事实或原始链接时提议检索，用户拒绝联网则不得提议联网。"
    "无法确定必要信息时直接提问。提议不代表执行成功。可用能力："
    + json.dumps({k:v.description for k,v in CATALOG.items()}, ensure_ascii=False) + SCOPE_RULE
)


def chat_guide(has_draft):
    return GUIDE + (FOLLOWUP if has_draft else "") + (
        "\n先在内部选择一种回复方式，整轮只用一种。"
        "\n需要工具：直接以 " + PREFIX + " 开头，只给上述一行提议，禁止先写正文。"
        "\n直接回答：用自然中文先给结论，需要时给一个能马上尝试的做法。"
        "默认一小段，三条以内、120字内，答完即停，省去标题、复述、重复总结和例行追问。"
        "用户指定的详略、格式和完整交付要求优先，必要的风险提示要保留。"
        "效果取决于条件时点明关键条件，不保证结果或编造数字。"
        "\n缺少决定性信息：只问最必要的问题。")


def repair_prompt():
    return ("重新根据用户原始请求选择一个工具。仅返回 JSON 对象，恰好包含 tool 和 query 两个字符串字段，"
            "不要前缀、注释或代码围栏。不确定、用户拒绝或不能安全处理时返回 {}。"
            "公开检索不得包含个人信息或凭据。工具名与用途："
            + json.dumps({k:v.description for k,v in CATALOG.items()}, ensure_ascii=False) + SCOPE_RULE)


def parse_proposal(raw):
    if len(raw)>1024:
        raise ValueError("oversize")
    return checked_proposal(json.loads(raw,object_pairs_hook=strict_object))


def _framed_stream(chunks, proposal, retry, diagnostics):
    """只缓冲可能的控制前缀，普通回答继续流式传输。异常提议也要读完引擎。"""
    buf = ""
    plain = False
    for chunk in chunks:
        if not chunk:
            continue
        if plain:
            yield chunk
            continue
        buf = (buf + chunk).lstrip()[:1025] if buf.startswith(PREFIX) else (buf + chunk).lstrip()
        if buf.startswith(PREFIX) or PREFIX.startswith(buf):
            continue
        plain = True
        yield buf
    if not plain and buf:
        if not buf.startswith(PREFIX):
            yield buf
            return
        try:
            if len(buf) > 1024:
                raise ValueError()
            try:
                proposal.update(parse_proposal(buf[len(PREFIX):]))
            except json.JSONDecodeError:
                if diagnostics is not None:
                    diagnostics["initial"]="invalid_json"
                if retry is None:
                    raise
                # 首次生成已经排空。只允许一次重新提议，不修补原文、不重放任何工具。
                proposal.update(parse_proposal(retry()))
        except (ValueError, RecursionError) as exc:
            if diagnostics is not None:
                diagnostics["failure"]=("invalid_json" if isinstance(exc,json.JSONDecodeError)
                                        else "schema_or_limit")
            yield "未能核对工具请求，未执行操作。请明确查询范围。"
            return
        yield "建议" + CATALOG[proposal["tool"]].description + "。请核对范围，尚未执行。"


def route_stream(chunks, proposal, retry=None, diagnostics=None):
    """只有首行的独立协议消息可形成提议。正文之后的控制行不得执行或进入历史。"""
    line_start = False
    pending = ""
    hidden = False
    for chunk in _framed_stream(chunks, proposal, retry, diagnostics):
        if hidden:
            continue
        for part in chunk.splitlines(keepends=True):
            if line_start:
                pending += part
                prefix = pending.lstrip(" \t")
                if prefix.startswith(PREFIX):
                    hidden = True
                    if diagnostics is not None:
                        diagnostics["failure"] = "mixed_output"
                    yield "本次未生成有效的确认卡，未执行任何操作。"
                    break
                if PREFIX.startswith(prefix) and len(pending)<=64:
                    continue
                part,pending = pending,""
            yield part
            line_start = part.endswith(("\r","\n"))
    if pending and not hidden:
        yield pending
