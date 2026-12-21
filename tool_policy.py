"""One immutable policy for both execution paths. No implicit grants."""
from dataclasses import dataclass
from types import MappingProxyType

@dataclass(frozen=True)
class Spec:
    family: str
    label: str
    action: str = "read"
    memory: bool = False

TOOLS=MappingProxyType({
    "clock.today":Spec("agenda","当前日期"),
    "tasks.list":Spec("agenda","待办查询"),
    "tasks.conflicts":Spec("agenda","提醒冲突"),
    "tasks.preview_reschedule":Spec("agenda","改期预览","preview"),
    **{key:Spec("workspace",label,memory=key.startswith("memory.")) for key,label in {
    "goals.progress":"目标进度和下一步",
    "today.brief":"今日简报",
    "today.plan":"今日行动建议与时间冲突",
    "session.note":"本会话临时信息",
    "memory.goals":"经确认的个人目标",
    "memory.recall":"与问题相关的已确认记忆",
    }.items()}
})

def permitted(family, *, memory=False, propose=False):
    return {key:spec.label for key,spec in TOOLS.items()
            if spec.family==family and (not spec.memory or memory is True)
            and (spec.action=="read" or (spec.action=="preview" and propose is True))}
