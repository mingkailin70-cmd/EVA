"""把已授权的日计划焦点交接给现有的目标改期确认流程。"""
from contextlib import closing

import goal_watch
import life
import weekly_review


def prepare(port, results, goal_id, now):
    """仅可信宿主在用户选中焦点目标后调用；不接受模型提供的身份或路径。"""
    if type(goal_id) is not int or goal_id < 1:
        raise ValueError("goal_required")
    value = port.host_review(results)
    # 只允许已在本次授权快照中展示的个人目标，不扩展任意目标 ID。
    eligible = set()
    for card in value.get("daily", {}).get("focus", []):
        if card["kind"] == "watch":
            eligible.update(ref["id"] for ref in card["refs"] if ref["kind"] == "goal")
        eligible.update(row["goal_id"] for row in card.get("goalRefs", []))
    if goal_id not in eligible:
        raise PermissionError("goal_not_in_review")
    if now.utcoffset() is None or now < port.now:
        raise ValueError("aware_current_time_required")
    owner = port.scope[1]

    def commit_guard(db):
        # 旧周计划入口也必须复核日计划授权，防止换会话/任务、过期或目标转项目后仍提交。
        port._scope()
        if not life.allowed(db, owner):
            raise PermissionError("review_changed")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_projects'").fetchone():
            if db.execute("SELECT 1 FROM goal_projects WHERE goal_id=?", (goal_id,)).fetchone():
                raise PermissionError("project_goal_requires_project_scope")

    view = None
    with closing(port.connect()) as db:
        # 与原预览器共用短事务；只生成原有内存票据，不提交任务。
        db.execute("BEGIN IMMEDIATE")
        try:
            port._scope()
            if port._version(db) != port.rev or not life.allowed(db, owner):
                raise PermissionError("review_changed")
            commit_guard(db)
            state, source = goal_watch.snapshot(db, goal_id, now)
            if state != goal_watch.ACTIVE or source is None:
                raise PermissionError("goal_not_active")
            view = weekly_review.change(db, {"action":"review_move","session":owner,"id":goal_id}, now, commit_guard=commit_guard)
            port._scope()
            # 正常只产生内存票据；绝不提交数据库修改。
        except BaseException:
            if view and view.get("token"):
                weekly_review.change(db, {"action":"cancel_move","session":owner,"token":view["token"]}, now)
            raise
        finally:
            db.rollback()
    return {"state":"awaiting_confirmation" if view["token"] else "no_moves",
            "writes":0, "preview":view, "confirm_action":"confirm_move",
            "cancel_action":"cancel_move"}
