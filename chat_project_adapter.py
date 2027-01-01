"""Host adapter: a consumed chat suggestion can only open an existing KB preview."""
from chat_capabilities import checked_proposal, ProposalError
from goal_host import Denied
import project_port as pp

TOOL = "project.search_passages"


def prepare_chat_project(host, projects, drafts, owner, epoch, payload, *, at=None):
    """Call from an authenticated chat handler; owner/epoch are host-owned.

    The user submits only a matching draftToken/query.  Return the ordinary
    GoalHost consent card; never run the search here or mint permissions.
    """
    if type(payload) is not dict or set(payload) != {"draftToken", "query"}:
        raise Denied()
    token, query = payload["draftToken"], payload["query"]
    try:
        validated = checked_proposal({"tool": TOOL, "query": query})
    except ProposalError:
        raise Denied() from None
    if validated["query"] != query:
        raise Denied()
    # 一次性聊天草稿仅限定查询语义，不等于读取授权。
    draft = drafts.consume(owner, token, epoch, at=at)
    if draft != {"tool": TOOL, "query": query}:
        raise Denied()
    with host.lock:
        if owner in host.access_pending or host.version(owner) is None:
            raise Denied()
    project = projects.open_selected(owner)
    if project is None:
        raise Denied()
    # 复用当前登记项目与原有确认、版本校验、首字节栅栏。
    try:
        host.bind_project(owner, project)
        return host.prepare(owner, goal=pp.KB_GOAL, question=query, scope=pp.SCOPE)
    except BaseException:
        host.release_idle_managed(owner)
        raise
