"""聊天草稿进入已有登记文件工作台；操作选择和确认仍由本机完成。"""
from chat_capabilities import checked_proposal, ProposalError

TOOL = "project.file_workbench"


def prepare_chat_file_workbench(registry, drafts, owner, epoch, payload, *, current, at=None):
    """仅经认证聊天宿主调用；current(owner, epoch) 必须检查单调会话代次。"""
    if type(payload) is not dict or set(payload) != {"draftToken", "query"} or not callable(current):
        raise PermissionError("invalid_chat_file_workbench")
    query = payload["query"]
    try:
        validated = checked_proposal({"tool": TOOL, "query": query})
    except ProposalError:
        raise PermissionError("invalid_chat_file_workbench") from None
    if query != validated["query"] or current(owner, epoch) is not True:
        raise PermissionError("chat_scope_changed")
    if drafts.consume(owner, payload["draftToken"], epoch, at=at) != {"tool": TOOL, "query": query}:
        raise PermissionError("chat_draft_changed")
    # 只建立当前登记根的选择任务。query 不被解释为路径、文件名、操作参数或许可。
    result = registry.offer_chat(owner, lambda: current(owner, epoch) is True)
    return {**result, "tool": TOOL, "note": "请在本机选择具体文件和操作并核对预览；目前没有写入。"}
