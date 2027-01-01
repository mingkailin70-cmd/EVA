"""下周复习计划。确认时由调用方开启写事务，重新核对后整组提交。"""

import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from threading import Lock

import life
import profile_local
import reschedule
from reschedule import SESSION_LENGTH
from plan import Span, first_free

_lock = Lock()
_pending = {}



def initialize(db):
    db.execute("CREATE TABLE IF NOT EXISTS schedule_version(id INTEGER PRIMARY KEY, rev INTEGER NOT NULL)")
    db.execute("INSERT OR IGNORE INTO schedule_version VALUES(1,0)")
    # 版本号用于识别预览后发生的写入，包括撤权后又重新授权。
    for table in ("entries", "life_rules", "memory_access", "goals", "goal_steps"):
        for action in ("INSERT", "UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS weekly_{table}_{action}
                AFTER {action} ON {table} BEGIN
                UPDATE schedule_version SET rev=rev+1 WHERE id=1; END""")


def review_starts(slots, monday):
    if not isinstance(slots, list) or len(slots) != 3:
        raise ValueError("请选择三个复习时段。")
    starts = []
    for slot in slots:
        if type(slot) != str or not re.fullmatch(r"[0-6] (?:0[7-9]|1[0-9]|20|21):[0-5][0-9]", slot):
            raise ValueError("可选时段为 07:00 至 22:00。")
        day, clock = slot.split()
        start = monday + timedelta(days=int(day), hours=int(clock[:2]), minutes=int(clock[3:]))
        if start.hour == 21 and start.minute:
            raise ValueError("最后一个可选起点为 21:00。")
        starts.append(start)
    if len({x.date() for x in starts}) != 3:
        raise ValueError("请选三个不同的日期。")
    return sorted(starts)


def occupied_slots(db, monday):
    # 目前只有提醒时间，统一按半小时估算占用。
    end = monday + timedelta(days=7)
    busy = []
    for (due,) in db.execute("SELECT due FROM entries WHERE kind='task' AND done=0 AND due IS NOT NULL"):
        at = datetime.fromisoformat(due).astimezone(life.BJ)
        # 保留真实起点，结束向上取整到分钟，不与其他目标重叠。
        finish = at + SESSION_LENGTH
        if finish.second or finish.microsecond:
            finish = finish.replace(second=0, microsecond=0) + timedelta(minutes=1)
        if at < end and finish > monday:
            busy.append(Span(at, finish))
    for rule in db.execute("SELECT * FROM life_rules"):
        for _, at in life.occurrences(rule, monday):
            if monday <= at < end:
                busy.append(Span(at, at + SESSION_LENGTH))
    return busy


def preview(db, owner, slots, now):
    if not life.allowed(db, owner):
        raise ValueError("请先允许本会话读取记忆。")
    goal = profile_local.learning_goal(db, owner)
    if not goal:
        raise ValueError("请先保存一条当前学习目标，例如“我的学习目标是学英语”。")
    local = now.astimezone(life.BJ)
    monday = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=7 - local.weekday())
    starts = review_starts(slots, monday)
    busy = occupied_slots(db, monday)
    title = "复习 · " + goal
    signature = json.dumps(["weekly", goal, monday.date().isoformat()], ensure_ascii=False)
    if db.execute("SELECT 1 FROM goals WHERE signature=?", (signature,)).fetchone():
        raise ValueError("已安排此目标下周的复习。")
    result = []
    for i, start in enumerate(starts, 1):
        window = Span(start, start + timedelta(hours=1))
        free = first_free(window, busy, SESSION_LENGTH)
        if not free:
            raise ValueError(f"{start:%m-%d %H:%M} 起的一小时内没有连续 30 分钟，请调整时段。")
        at = free.start
        result.append(
            dict(
                due=at.astimezone(timezone.utc).isoformat(),
                shifted=at != start,
                title=f"{title} · 第 {i}/3 次",
            )
        )
    rev = db.execute("SELECT rev FROM schedule_version WHERE id=1").fetchone()[0]
    return rev, title, signature, result


def _confirm_guard(guard, db):
    if guard is not None:
        try:
            guard(db)
        except PermissionError as exc:
            # 复用既有目标确认 HTTP 的 ValueError 处理与事务回滚。
            raise ValueError("日计划授权或目标归属已变化，请重新预览。") from exc


def change(db, p, now, *, commit_guard=None):
    if not db.in_transaction:
        raise RuntimeError("transaction required")
    owner = p["session"]
    action = p["action"]
    # 只有可信宿主可绑定确认守卫；HTTP 参数不能提供此函数。
    if commit_guard is not None and (action != "review_move" or not callable(commit_guard)):
        raise ValueError("invalid_commit_guard")
    if action in ("review_week", "review_move"):
        moving = action == "review_move"
        key = "id" if moving else "slots"
        if set(p) != {"action", "session", key}:
            raise ValueError("请检查预览参数。")
        # 新预览即替代同一会话的旧票，即使新目标没有可调时段。
        with _lock:
            for k in list(_pending):
                if _pending[k][0] <= time.monotonic() or _pending[k][1] == owner:
                    del _pending[k]
        if moving:
            arg = p["id"]
            if commit_guard is not None:
                commit_guard(db)
            snapshot = reschedule.preview(db, owner, arg, now)
            view = {k: v for k, v in snapshot.items() if k != "rev"}
            if not view["items"]:
                return dict(token=None, **view)
        else:
            snapshot = preview(db, owner, p["slots"], now)
            arg = list(p["slots"])
            view = dict(items=snapshot[-1])
        token = secrets.token_urlsafe(24)
        with _lock:
            if len(_pending) >= 64:
                raise ValueError("预览过多，请稍后再试。")
            _pending[token] = (time.monotonic() + 300, owner, arg, now, snapshot, commit_guard, action.replace("review_", "confirm_"))
        return dict(token=token, **view)
    if action == "cancel_move":
        if set(p) != {"action", "session", "token"} or type(p["token"]) is not str:
            raise ValueError("请检查预览参数。")
        # 明确关闭预览只撤销本会话的重排票，不修改任务或其他会话。
        with _lock:
            ticket = _pending.get(p["token"])
            if not ticket or ticket[1] != owner or ticket[-1] != "confirm_move":
                # 重试、已消费票或其他会话统一不修改任何状态，不泄露票据归属。
                return {"ok": True, "cancelled": False}
            del _pending[p["token"]]
        return {"ok": True, "cancelled": True}
    if action not in ("confirm_week", "confirm_move") or set(p) != {"action", "session", "token"} or type(p["token"]) != str:
        raise ValueError("请重新预览。")
    # 同一张票据只消费一次，失败后要求重新预览。
    with _lock:
        ticket = _pending.get(p["token"])
        if not ticket or ticket[1] != owner or ticket[-1] != action:
            raise ValueError("预览无效或已提交。")
        del _pending[p["token"]]
    limit, _, arg, issued, snapshot, guard, _ = ticket
    if time.monotonic() >= limit or not issued <= now < issued + timedelta(minutes=5):
        raise ValueError("预览已过期。")
    if action == "confirm_move":
        _confirm_guard(guard, db)
        # 使用预览时刻重算方案，提交时仍要保证每个新时间都在未来。
        if reschedule.preview(db, owner, arg, issued) != snapshot:
            raise ValueError("日程或目标已变化，请重新预览。")
        # 除版本外，时钟推进也可能让原步骤进入执行时段。
        # 在任何写入前核对整组，绝不在旧预览下移动刚开始的步骤。
        for item in snapshot["items"]:
            if datetime.fromisoformat(item["due"]) <= now:
                raise ValueError("新时段已过，请重新预览。")
            if item["before"] and issued <= datetime.fromisoformat(item["before"]) <= now:
                raise ValueError("原步骤可能已开始，请重新预览。")
        for item in snapshot["items"]:
            updated = db.execute("""UPDATE entries SET due=?
                WHERE id=? AND due IS ? AND kind='task' AND done=0""",
                (item["due"], item["id"], item["before"]))
            if updated.rowcount != 1:
                raise ValueError("任务已变化，请重新预览。")
        # 同一事务内读回整组结果，任一项不符就回滚。
        for item in snapshot["items"]:
            row = db.execute("SELECT due,done FROM entries WHERE id=?", (item["id"],)).fetchone()
            if not row or tuple(row) != (item["due"], 0):
                raise ValueError("调整结果不一致，请重新预览。")
        _confirm_guard(guard, db)
        return dict(ok=True, id=arg)
    if preview(db, owner, arg, now) != snapshot:
        raise ValueError("日程、权限或目标已变化，请重新预览。")
    _, title, key, items = snapshot
    gid = db.execute("INSERT INTO goals(title,signature,total) VALUES(?,?,3)", (title, key)).lastrowid
    for item in items:
        eid = db.execute(
            "INSERT INTO entries(kind,content,due) VALUES('task',?,?)", (item["title"], item["due"])
        ).lastrowid
        db.execute("INSERT INTO goal_steps VALUES(?,?)", (gid, eid))
    saved = db.execute("""SELECT e.content,e.due FROM goal_steps s JOIN entries e ON e.id=s.entry_id
                          WHERE s.goal_id=? ORDER BY e.due""", (gid,))
    if list(map(tuple, saved)) != [(item["title"], item["due"]) for item in items]:
        raise ValueError("复习安排校验失败，请重新预览。")
    return dict(ok=True, id=gid)
