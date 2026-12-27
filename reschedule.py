"""按已登记的日程预览目标重排，不写入任务或提醒。"""

from datetime import datetime, timedelta, timezone

import life
import goal_watch
from plan import Span, Task, propose

SESSION_LENGTH = timedelta(minutes=30)


def preview(db, owner, goal_id, now):
    if not db.in_transaction or now.utcoffset() is None:
        raise ValueError("请在同一事务中提供带时区的当前时间。")
    if not life.allowed(db, owner):
        raise ValueError("请先允许本会话读取记忆。")
    if type(goal_id) is not int or goal_id < 1 or goal_id >= 2**63:
        raise ValueError("请选择有效目标。")
    goal = db.execute("SELECT title,total FROM goals WHERE id=? AND stopped=0", (goal_id,)).fetchone()
    if not goal:
        raise ValueError("目标不存在或已停止。")

    # 与目标复查使用同一完整性判定，不按残存步骤生成可提交的新建议。
    state,source=goal_watch.snapshot(db,goal_id,now) if type(goal[1]) is int else ("source_changed",None)
    if source is None or state not in ("active","completed"):
        raise ValueError("目标关联步骤缺失或记录异常，请先核对，未生成改期预览。")
    now = now.astimezone(life.BJ)
    start = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = now + timedelta(days=7)
    day = now.replace(hour=7, minute=0, second=0, microsecond=0)
    windows = [Span(day + timedelta(days=i), day + timedelta(days=i, hours=15)) for i in range(8)]
    tasks, busy, originals = [], [], {}
    rows = db.execute("""
        SELECT e.id,CASE WHEN s.goal_id=? THEN e.content END,e.due,e.done,s.goal_id FROM entries e
        LEFT JOIN goal_steps s ON e.id=s.entry_id
        WHERE e.kind='task' AND (s.goal_id=? OR (e.done=0 AND e.due IS NOT NULL))
        ORDER BY e.id
    """, (goal_id,goal_id))
    for eid, title, due, done, parent in rows:
        slot = None
        if due:
            at = datetime.fromisoformat(due)
            if at.utcoffset() is None:raise ValueError("已登记时段缺少时区，无法安全重排。")
            at = at.astimezone(life.BJ)
            slot = Span(at, at + SESSION_LENGTH)
        # 其他目标只贡献占用，超出本周范围的未来安排不提前。
        if parent != goal_id:
            if slot and slot.end > now and slot.start < end:
                busy.append(slot)
        elif not done and slot and slot.start <= now < slot.end:
            busy.append(slot)
        elif done or not slot or slot.end <= end:
            tasks.append(Task(str(eid), 30, planned=slot, done=bool(done)))
            originals[str(eid)] = title, due
        elif slot.start < end:
            busy.append(slot)
    for rule in db.execute("SELECT * FROM life_rules"):
        for _, at in life.occurrences(rule, now):
            if now <= at + SESSION_LENGTH and at < end:
                busy.append(Span(at, at + SESSION_LENGTH))

    result = propose(now=start, until=end, tasks=tasks, availability=windows, busy=busy)
    items = []
    for delta in result["changes"]:
        key = delta["task_id"]
        title, before = originals[key]
        due = datetime.fromisoformat(delta["to"]["start"]).astimezone(timezone.utc)
        items.append(dict(id=int(key), title=title, before=before, due=due.isoformat(), reason=delta["reason"]))
    rev = db.execute("SELECT rev FROM schedule_version WHERE id=1").fetchone()[0]
    return dict(rev=rev, id=goal_id, title=goal[0], items=items, advisories=result["advisories"],
                completed_preserved=result["completed_preserved"])
