"""Build a read-only action list from one snapshot of EVA's local data."""
from collections import defaultdict
from datetime import datetime, timedelta

import life
import profile_local


def _short(text, limit=60):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _window(now, slots):
    """Suggest 20 minutes clear of reminder points, with a 15-minute margin."""
    pad = timedelta(minutes=15)
    length = timedelta(minutes=20)
    start = max(now.replace(hour=7, minute=0, second=0, microsecond=0), now)
    if start.second or start.microsecond:
        start = start.replace(second=0, microsecond=0) + timedelta(minutes=1)
    finish = start.replace(hour=22, minute=0)
    for slot in sorted(slots):
        if slot - pad >= start + length:
            break
        start = max(start, slot + pad)
    if start + length <= finish:
        return f"{start:%H:%M}–{start + length:%H:%M}"
    return None


def plan(db, session, now):
    """Never commit or roll back the caller's transaction."""
    own = not db.in_transaction
    if own:
        db.execute("BEGIN")
    try:
        return _build(db, session, now.astimezone(life.BJ))
    finally:
        if own:
            db.rollback()


def _build(db, session, now):
    brief = life.briefing(db, now)
    tools = ["今日简报", "提醒时间核对"]
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    slots = defaultdict(list)
    rows = db.execute("""SELECT due, content FROM entries WHERE kind='task' AND done=0
                         AND due>=? AND due<? ORDER BY due,id""",
                      (now.astimezone(life.UTC).isoformat(), end.astimezone(life.UTC).isoformat()))
    for row in rows:
        due = datetime.fromisoformat(row["due"]).astimezone(life.BJ)
        slots[due.replace(second=0, microsecond=0)].append(_short(row["content"], 32))
    for rule in db.execute("SELECT * FROM life_rules ORDER BY id"):
        for _, delivery in life.occurrences(rule, now):
            if now <= delivery < end:
                slots[delivery].append("周期 · " + _short(rule["label"], 32))

    points = sorted(slots)
    conflicts = [t for t in points if len(slots[t]) > 1]
    steps = []

    def add(title, reason):
        steps.append({"title": title, "reason": reason})

    def describe(t):
        labels = slots[t]
        if len(labels) > 1:
            suffix = f" 等 {len(labels)} 项" if len(labels) > 2 else ""
            add(f"核对 {t:%H:%M} 的提醒", "、".join(labels[:2]) + suffix + " 在同一分钟。请核实是否需要改期。")
        else:
            add(f"{t:%H:%M} · {labels[0]}", "这是今天接下来的首条提醒，可以先确认准备事项。")

    first = points[0] if points else None
    urgent = first and first <= now + timedelta(hours=1)
    if urgent:
        describe(first)
    if brief["late"]:
        add("核对最早逾期的待办", _short(brief["late"][0]) + "。已做完可标记完成，否则考虑重新安排。")
    if first and not urgent:
        describe(first)
    if conflicts and conflicts[0] != first:
        describe(conflicts[0])

    goal = None
    if life.allowed(db, session):
        profile = profile_local.profile(db, session)
        if profile["allowed"]:
            tools.append("当前目标")
            goal = next((item["text"] for group in profile["groups"] if group["label"] == "当前目标"
                         for item in group["items"]), None)
    if goal or brief["open"]:
        window = _window(now, points)
        tools.append("提醒间隔")
        title = "推进个人目标" if goal else "整理未定时间的待办"
        reason = _short(goal) if goal else f"还有 {brief['open']} 项未定时间，可先挑一项确定下一步"
        if window:
            add(f"{window} · {title}", reason + "。这段时间未见已登记的提醒，实际是否有空请自行确认。")
        else:
            add(title, reason + "。今天 22:00 前未找到合适的 20 分钟提醒间隔，可另选时间。")
    if brief["tomorrow"] and not urgent:
        add("提前看看明天的安排", _short(brief["tomorrow"][0]) + "。这是明天首条单次提醒。")
    if not steps:
        add("今天暂时不用排新任务", "没有待处理的逾期事项或今日剩余提醒。")
    summary = (f"今日剩余 {len(brief['today'])} 项定时待办，逾期 {len(brief['late'])} 项。"
               f"含周期提醒在内，今天接下来有 {len(conflicts)} 个重叠时间点。仅供参考，未修改日程。")
    return {"summary": summary, "steps": steps, "tools": tools}
