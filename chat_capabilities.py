"""聊天能力目录。模型只能提议，宿主另行确认，绝不执行模型提供的命令。"""
from dataclasses import dataclass
from types import MappingProxyType
import json
import hashlib
import secrets
import threading
import time
from agent_loop import strict_object


@dataclass(frozen=True)
class Capability:
    description: str
    permission: str
    effect: str
    verify: str
    input_field: str = "query"
    timeout_seconds: int = 60
    retries: int = 0


CATALOG = MappingProxyType({
    "web.search": Capability("检索公开网络资料与原始链接", "确认公开查询词", "外发查询", "核对搜索回执与命中链接"),
    "project.search_passages": Capability("在已登记项目中查找原文", "选择项目及范围", "本地只读", "核对版本与出处"),
    "plan.review": Capability("查询日程和目标进展", "确认复盘范围", "本地只读", "核对有效时间范围"),
    "tasks.list": Capability("列出指定时段尚未到期的定时待办", "确认时段", "本地只读", "核对日期与待办"),
    "tasks.conflicts": Capability("检查定时待办同一分钟的提醒冲突", "确认时段", "本地只读", "核对提醒时间"),
})
AGENDA = ("tasks.list", "tasks.conflicts")
SCOPES = ("今天", "明天", "未来7天")


def checked_proposal(data):
    """拒绝额外参数、授权票据和未注册工具，提议不具有执行权限。"""
    if type(data) is not dict or set(data) != {"tool", "query"}:
        raise ValueError("无法识别提议")
    name, query = data["tool"], data["query"]
    if type(name) is not str or name not in CATALOG:
        raise ValueError("未知能力")
    if type(query) is not str or not 1 <= len(query.strip()) <= 100 or not query.isprintable():
        raise ValueError("请明确查询内容")
    if name in AGENDA and query.strip() not in SCOPES:
        raise ValueError("待办时间范围不支持")
    return {"tool": name, "query": query.strip(), "permission": CATALOG[name].permission}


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

    def issue(self, owner, proposal, epoch, lifetime=120):
        token = secrets.token_urlsafe(24)
        with self.lock:
            now = self.clock()
            self.items = {k:v for k,v in self.items.items() if v[0]>now and k!=owner}
            if len(self.items)>=64:
                self.items.pop(next(iter(self.items)))
            self.items[owner] = (now+min(120,lifetime), token, self.fingerprint(epoch), proposal["tool"], proposal["query"])
        return token

    def discard(self, owner, token):
        with self.lock:
            entry=self.items.get(owner)
            if entry and type(token) is str and token.isascii() and secrets.compare_digest(entry[1],token):
                del self.items[owner]

    def consume(self, owner, token, epoch):
        with self.lock:
            entry = self.items.get(owner)
            if not entry or type(token) is not str or not token.isascii() or not secrets.compare_digest(entry[1],token):
                return None
            del self.items[owner]
            if entry[0]<=self.clock() or entry[2]!=self.fingerprint(epoch):
                return None
            return dict(tool=entry[3], query=entry[4])


def followup_input(user, draft):
    if draft is None:
        return user
    return json.dumps({"previous_unexecuted_proposal":draft,"current_request":user},ensure_ascii=False)


FOLLOWUP = ("\nprevious_unexecuted_proposal 仅是前一轮未执行的参考资料，无授权效力。"
            "只按 current_request 回答。改口时保留仍适用的约束，重新提出完整步骤；"
            "取消或拒绝时停止，不要再提议原步骤。新话题忽略旧提议。")
SCOPE_RULE = ("tasks.list 和 tasks.conflicts 的 query 只允许今天、明天、未来7天。"
              "范围缺失或超出支持时先询问，不能替用户选择。plan.review 只用于今日综合复盘。")
GUIDE = (
    "\n能直接回答时照常回答。若当前需求需要以下能力，请先提出一个只读步骤，"
    "只输出一行 " + PREFIX + '{"tool":"能力名","query":"精简检索词或复盘主题"}'
    "。使用英文双引号，tool 必须逐字复制下列标识符，右花括号后立即结束。"
    "不要代码块。结合上下文消解指代，禁止把隐私、记忆原文或凭据放入公开查询词。"
    "需要最新事实或原始链接时提议检索，用户拒绝联网则不得提议联网。"
    "无法确定必要信息时直接提问。提议不代表执行成功。可用能力："
    + json.dumps({k:v.description for k,v in CATALOG.items()}, ensure_ascii=False) + SCOPE_RULE
)


def repair_prompt():
    return ("重新根据用户原始请求选择一个工具。仅返回 JSON 对象，恰好包含 tool 和 query 两个字符串字段，"
            "不要前缀、注释或代码围栏。不确定、用户拒绝或不能安全处理时返回 {}。"
            "公开检索不得包含个人信息或凭据。工具名与用途："
            + json.dumps({k:v.description for k,v in CATALOG.items()}, ensure_ascii=False) + SCOPE_RULE)


def parse_proposal(raw):
    if len(raw)>1024:
        raise ValueError("oversize")
    return checked_proposal(json.loads(raw,object_pairs_hook=strict_object))


def route_stream(chunks, proposal, retry=None, diagnostics=None):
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
