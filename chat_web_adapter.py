"""Chat suggestion -> existing public search consent preview."""
from chat_capabilities import checked_proposal, ProposalError

TOOL = "web.search"


def prepare_chat_web(desk, drafts, owner, epoch, payload, *, current, at=None):
    """Owner/epoch/current are host-owned. Existing confirmation does the I/O."""
    if type(payload) is not dict or set(payload) != {"draftToken","query"}:
        raise PermissionError("invalid_chat_search")
    token, query = payload["draftToken"], payload["query"]
    try:
        validated = checked_proposal({"tool":TOOL,"query":query})
    except ProposalError:
        raise PermissionError("invalid_chat_search") from None
    if validated["query"] != query or not callable(current):
        raise PermissionError("invalid_chat_search")
    # 聊天草稿不是联网授权；会话失效时拒绝旧票据。
    def scope_current():
        return current(owner,epoch) is True
    if not scope_current():
        raise PermissionError("chat_scope_changed")
    draft = drafts.consume(owner,token,epoch,at=at)
    if draft != {"tool":TOOL,"query":query}:
        raise PermissionError("chat_draft_changed")
    preview = desk.prepare(owner,query,scope_current=scope_current)
    return {**preview,"state":"await_consent","tool":TOOL,"writes":0,
            "note":"确认后将上述查询词发送给 Bing；仅返回检索候选和回执，不读取原页，不视为已核验引用。"}
