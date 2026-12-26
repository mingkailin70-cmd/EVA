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
    "agenda.load":Spec("workflow","未来七天待办数量与时间冲突"),
    "goals.load":Spec("workflow","进行中的目标数量"),
    "focus.suggest":Spec("workflow","根据日程冲突与目标负荷建议下一步"),
    "release.latest":Spec("workflow","查询 PolyStrata 最新正式发布"),
    "device.summary":Spec("workflow","本机硬件和构建版本"),
    "release.compare":Spec("workflow","对照版本与架构"),
    "weekend.preview":Spec("workflow","周末冲突检查与提醒预览","preview"),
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

PROJECT_TOOLS=MappingProxyType({
    "project.summary_counts":Spec("project","当前项目摘要",memory=True),
    "project.preview_records":Spec("project","核对原记录与冲突",memory=True),
})

KB_TOOLS=MappingProxyType({"project.search_passages":Spec("project_kb","登记文档关键词检索",memory=True)})

def permitted(family, *, memory=False, propose=False, catalog=TOOLS):
    return {key:spec.label for key,spec in catalog.items()
            if spec.family==family and (not spec.memory or memory is True)
            and (spec.action=="read" or (spec.action=="preview" and propose is True))}
