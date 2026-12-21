"""下周复习计划。确认时由调用方开启写事务，重新核对后整组提交。"""

import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from threading import Lock

import life
import profile_local
from plan import Span, first_free

_lock = Lock()
_pending = {}
SESSION_LENGTH = timedelta(minutes=30)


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
        at = datetime.fromisoformat(due).astimezone(life.BJ).replace(second=0, microsecond=0)
        if monday <= at < end:
            busy.append(Span(at, at + SESSION_LENGTH))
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


def change(db, p, now):
    if not db.in_transaction:
        raise RuntimeError("transaction required")
    owner = p["session"]
    if p["action"] == "review_week" and set(p) == {"action", "session", "slots"}:
        snapshot = preview(db, owner, p["slots"], now)
        token = secrets.token_urlsafe(24)
        with _lock:
            for k in list(_pending):
                if _pending[k][0] <= time.monotonic() or _pending[k][1] == owner:
                    del _pending[k]
            if len(_pending) >= 64:
                raise ValueError("预览过多，请稍后再试。")
            _pending[token] = (time.monotonic() + 300, owner, list(p["slots"]), now, snapshot)
        return dict(token=token, items=snapshot[-1])
    if p["action"] != "confirm_week" or set(p) != {"action", "session", "token"} or type(p["token"]) != str:
        raise ValueError("请重新预览。")
    # 同一张票据只消费一次，失败后要求重新预览。
    with _lock:
        ticket = _pending.get(p["token"])
        if not ticket or ticket[1] != owner:
            raise ValueError("预览无效或已提交。")
        del _pending[p["token"]]
    limit, _, slots, issued, snapshot = ticket
    if time.monotonic() >= limit or not issued <= now < issued + timedelta(minutes=5):
        raise ValueError("预览已过期。")
    if preview(db, owner, slots, now) != snapshot:
        raise ValueError("日程、权限或目标已变化，请重新预览。")
    _, title, key, items = snapshot
    gid = db.execute("INSERT INTO goals(title,signature,total) VALUES(?,?,3)", (title, key)).lastrowid
    for item in items:
        eid = db.execute(
            "INSERT INTO entries(kind,content,due) VALUES('task',?,?)", (item["title"], item["due"])
        ).lastrowid
        db.execute("INSERT INTO goal_steps VALUES(?,?)", (gid, eid))
    return dict(ok=True, id=gid)
