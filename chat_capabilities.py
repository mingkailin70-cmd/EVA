"""聊天能力目录。模型只能提议，宿主另行确认，绝不执行模型提供的命令。"""
from dataclasses import dataclass
from types import MappingProxyType
import json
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
})


def checked_proposal(data):
    """拒绝额外参数、授权票据和未注册工具，提议不具有执行权限。"""
    if type(data) is not dict or set(data) != {"tool", "query"}:
        raise ValueError("无法识别提议")
    name, query = data["tool"], data["query"]
    if type(name) is not str or name not in CATALOG:
        raise ValueError("未知能力")
    if type(query) is not str or not 1 <= len(query.strip()) <= 100 or not query.isprintable():
        raise ValueError("请明确查询内容")
    return {"tool": name, "query": query.strip(), "permission": CATALOG[name].permission}


PREFIX = "@EVA:"
GUIDE = (
    "\n能直接回答时照常回答。若当前需求需要以下能力，请先提出一个只读步骤，"
    "只输出一行 " + PREFIX + '{"tool":"能力名","query":"精简检索词或复盘主题"}，'
    "不要代码块。结合上下文消解指代，禁止把隐私、记忆原文或凭据放入公开查询词。"
    "需要最新事实或原始链接时提议检索，用户拒绝联网则不得提议联网。"
    "无法确定必要信息时直接提问。提议不代表执行成功。可用能力："
    + "；".join(f"{k}（{v.description}）" for k, v in CATALOG.items())
)


def route_stream(chunks, proposal):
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
            proposal.update(checked_proposal(json.loads(buf[len(PREFIX):], object_pairs_hook=strict_object)))
        except (ValueError, RecursionError):
            yield "未能核对工具请求，未执行操作。请明确查询范围。"
            return
        yield "建议" + CATALOG[proposal["tool"]].description + "。请核对范围，尚未执行。"
