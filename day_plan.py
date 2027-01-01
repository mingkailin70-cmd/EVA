"""Build a read-only action list from one snapshot of EVA's local data."""
from collections import defaultdict
from datetime import datetime, timedelta

import life
import profile_local
import goal_watch


def _short(text, limit=60):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _window(now, slots):
    """Suggest 20 minutes clear of reminder points, with a 15-minute margin."""
    pad = timedelta(minutes=15)
    length = timedelta(minutes=20)
    start = max(now.replace(hour=7, minute=0, second=0, microsecond=0), now)
    def ceil_minute(t):
        return t.replace(second=0, microsecond=0) + timedelta(minutes=1) if t.second or t.microsecond else t
    start = ceil_minute(start)
    finish = now.replace(hour=22, minute=0, second=0, microsecond=0)
    for slot in sorted(slots):
        if slot - pad >= start + length:
            break
        start = max(start, ceil_minute(slot + pad))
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
    notes=goal_watch.ordered_step_notes(db)
    brief = life.briefing(db, now, step_notes=notes)
    tools = ["今日简报", "提醒时间核对"]
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    slots = defaultdict(list)
    refs = defaultdict(list)
    # 只为推荐时段保留刚过期的提醒和精确秒数，不把它们当作下一项。
    window_slots = []
    margin_start = now - timedelta(minutes=15)
    rows = db.execute("""SELECT id,due, content FROM entries WHERE kind='task' AND done=0
                         AND julianday(due)>=julianday(?) AND julianday(due)<julianday(?) ORDER BY julianday(due),id""",
                      (margin_start.astimezone(life.UTC).isoformat(), end.astimezone(life.UTC).isoformat()))
    for row in rows:
        due = datetime.fromisoformat(row["due"]).astimezone(life.BJ)
        window_slots.append(due)
        if due < now:
            continue
        rounded=due.replace(second=0,microsecond=0)
        slots[rounded].append(_short(row["content"],32))
        refs[rounded].append({"kind":"task","id":row["id"]})
    for rule in db.execute("SELECT * FROM life_rules ORDER BY id"):
        # 简报、回顾和每日建议只是通知，不是用户登记的待办。
        if not life.readable_rule(rule) or rule["kind"] != "reminder":
            continue
        for _, delivery in life.occurrences(rule, now):
            if margin_start <= delivery < end:
                window_slots.append(delivery)
            if now <= delivery < end:
                slots[delivery].append("周期 · " + _short(rule["label"], 32))
                refs[delivery].append({"kind":"rule","id":rule["id"]})

    points = sorted(slots)
    conflicts = [t for t in points if len(slots[t]) > 1]
    steps = []
    ranked=[]

    def add(title, reason):
        steps.append({"title": title, "reason": reason})

    def order_note(t):
        # 仅展示当前卡片引用的已登记步骤，不改变时间排序或可执行性。
        affected=[f"代办 #{r['id']}：{notes[r['id']]}" for r in refs[t][:3] if r['kind']=='task' and r['id'] in notes]
        return (' '+'；'.join(affected)+'。') if affected else ''

    def describe(t):
        labels = slots[t]
        near=t<=now+timedelta(hours=1)
        if len(labels) > 1:
            suffix = f" 等 {len(labels)} 项" if len(labels) > 2 else ""
            add(f"核对 {t:%H:%M} 的提醒", "、".join(labels[:2]) + suffix + " 在同一分钟。请核实是否需要改期。"+order_note(t))
            ranked.append((0 if near else 3,t.isoformat(),{**steps[-1],"kind":"conflict","refs":refs[t][:3],"sourceCount":len(refs[t])}))
        else:
            notice=order_note(t)
            reason="这是今天接下来的首条登记提醒，请先核对步骤顺序。" if notice else "这是今天接下来的首条提醒，可以先确认准备事项。"
            add(f"{t:%H:%M} · {labels[0]}", reason+notice)
            ranked.append((1 if near else 4,t.isoformat(),{**steps[-1],"kind":"next","refs":refs[t][:1],"sourceCount":1}))

    first = points[0] if points else None
    urgent = first and first <= now + timedelta(hours=1)
    if urgent:
        describe(first)
    if brief["late"]:
        add("核对最早逾期的待办", _short(brief["late"][0]) + "。已做完可标记完成，否则考虑重新安排。")
        late=db.execute("SELECT id,due FROM entries WHERE kind='task' AND done=0 AND due IS NOT NULL AND julianday(due)<julianday(?) ORDER BY julianday(due),id LIMIT 1",(now.astimezone(life.UTC).isoformat(),)).fetchone()
        if late:ranked.append((2,late["due"],{**steps[-1],"kind":"overdue","refs":[{"kind":"task","id":late["id"]}],"sourceCount":1}))
    if first and not urgent:
        describe(first)
    if conflicts and conflicts[0] != first:
        describe(conflicts[0])

    goal = None
    personal = life.allowed(db, session)
    if personal:
        profile = profile_local.profile(db, session)
        if profile["allowed"]:
            tools.append("当前目标")
            goal = next((item["text"] for group in profile["groups"] if group["label"] == "当前目标"
                         for item in group["items"]), None)
    has_projects = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_projects'").fetchone()
    watch = _watch_focus(db, session, now, has_projects)
    action = None
    if watch:
        ranked.append(watch)
        action = _watch_action(db, session, now, watch[2], notes)
    if action or goal or brief["open"]:
        window = None if brief.get("invalidRules") else _window(now, window_slots)
        tools.append("提醒间隔")
        title = "推进个人目标" if goal else "整理未定时间的待办"
        reason = _short(goal) if goal else f"还有 {brief['open']} 项未定时间，可先挑一项确定下一步"
        if action:
            tools.append("目标复查")
            title, reason = action
        if brief.get("invalidRules"):
            add(title, reason + "。周期计划未能全部核对，暂不建议具体时段。")
        elif window:
            add(f"{window} · {title}", reason + "。这段时间未见已登记的提醒，实际是否有空请自行确认。")
        else:
            add(title, reason + "。今天 22:00 前未找到合适的 20 分钟提醒间隔，可另选时间。")
    if not urgent:
        # 简报按实际送达时间生成同一天的固定时间前缀，保留免打扰顺延。
        tomorrow = [(row, "这是明天首条单次提醒。") for row in brief["tomorrow"][:1]]
        tomorrow += [(row, "这是明天首条周期提醒（预计入箱）。")
                     for row in brief["recurringTomorrow"][:1]]
        if tomorrow:
            first_time = min(row[:11] for row, _ in tomorrow)
            reasons = [_short(row, 160) + "。" + detail
                       for row, detail in tomorrow if row[:11] == first_time]
            add("提前看看明天的安排", " ".join(reasons))
    if brief.get("invalidRules"):
        add("核对周期计划", f"有 {brief['invalidRules']} 条计划记录异常，未计入本次统计。")
    if not steps:
        add("今天暂时不用排新任务", "没有待处理的逾期事项或今日剩余提醒。")
    summary = (f"今日剩余 {len(brief['today'])} 项定时待办，逾期 {len(brief['late'])} 项。"
               f"含周期提醒在内，今天接下来有 {len(conflicts)} 个重叠时间点。仅供参考，未修改日程。")
    # The full existing plan deliberately describes only the first conflict.
    # Focus can still surface another actual same-minute group if it outranks a routine item.
    known_conflicts={r[1] for r in ranked if r[2]["kind"]=="conflict"}
    for t in conflicts[:3]:
        if t.isoformat() in known_conflicts:continue
        labels=slots[t];suffix=f" 等 {len(labels)} 项" if len(labels)>2 else ""
        ranked.append((0 if t<=now+timedelta(hours=1) else 3,t.isoformat(),{
            "kind":"conflict","title":f"核对 {t:%H:%M} 的提醒",
            "reason":"、".join(labels[:2])+suffix+" 在同一分钟。请核实是否需要改期。"+order_note(t),
            "refs":refs[t][:3],"sourceCount":len(refs[t])}))
    focus=[x[2] for x in sorted(ranked,key=lambda x:(x[0],x[1]))[:3]]
    # 仅为已展示的冲突来源附上实际目标归属，不推测项目关系。
    for card in focus:
        if card["kind"]!="conflict":continue
        card["goalRefs"]=[]
        if not personal:
            continue
        for ref in card["refs"]:
            if ref["kind"]!="task":continue
            row=db.execute("""SELECT g.id,g.title,g.total FROM goal_steps s JOIN goals g ON g.id=s.goal_id
                              WHERE s.entry_id=? AND g.stopped=0""",(ref["id"],)).fetchone()
            if row is None:
                continue
            state, source = _personal_snapshot(db, has_projects, row, now)
            if state == goal_watch.ACTIVE and source and ref["id"] in source["sourceIds"]:
                card["goalRefs"].append(dict(task_id=ref["id"],goal_id=row[0],title=_short(row[1],32)))
    if not focus:
        focus=[{"kind":"none","title":"暂无需要立即关注的登记提醒或目标复查","reason":"可以继续查看下方日常建议；未核对外部日历。","refs":[],"sourceCount":0}]
    return {"summary": summary, "steps": steps, "tools": tools,"focus":focus}


def _watch_action(db, session, now, card, notes):
    """只建议跟踪中且有个人授权的实际待办，项目另走项目权限。"""
    gid = card["refs"][0]["id"]
    watch = goal_watch.view(db, gid)
    if not watch or watch["state"] != goal_watch.ACTIVE or not card["sourceIds"]:
        return None
    try:
        if goal_watch.utc(datetime.fromisoformat(watch["expires"])) <= now:
            return None
        detail = goal_watch.attention(db, session, gid, now)
    except (PermissionError, ValueError, TypeError):
        return None
    # 有明确前序的步骤留待协调，避免建议跳过仍未完成的前序。
    item = next((p for p in detail["priorities"] if p["id"] not in notes), None)
    if not item:
        return None
    reason = item["reason"]
    if reason == "undated":
        suggestion = "这一步还没定时间，先确认下一步和合适的时段"
    else:
        due = datetime.fromisoformat(item["due"]).astimezone(life.BJ)
        advice = "已过登记时间，先核对是否已完成或需要改期" if reason == "overdue" else "先检查需要准备的事项"
        suggestion = f"登记时间 {due:%m-%d %H:%M}，{advice}"
    return (f"跟进目标 #{gid} · 待办 #{item['id']}",
            f"{_short(detail['title'], 32)} → {_short(item['title'])}。{suggestion}")


def _personal_snapshot(db, has_projects, row, now):
    # Keep invalid goal links out of both watch ranking and conflict attribution.
    if type(row["total"]) is not int or (
            has_projects and db.execute("SELECT 1 FROM goal_projects WHERE goal_id=?", (row["id"],)).fetchone()):
        return None, None
    return goal_watch.snapshot(db, row["id"], now.astimezone(life.UTC))


def _watch_focus(db,session,now,has_projects):
    # 在排名前核对授权和期限，避免失效记录暴露详情或挤掉可跟进的目标。
    if not life.allowed(db, session):
        return None
    # At most eight explicit active watches; one attention card from actual current rows.
    # An old check is a dated snapshot, not the current state.
    active=db.execute("""SELECT g.id,g.title,g.total,w.expires,w.next_due
        FROM goal_watches w JOIN goals g ON g.id=w.goal_id WHERE w.state='active'
        ORDER BY w.next_due,g.id LIMIT 8""").fetchall()
    if not active:return None
    cards=[]
    for r in active:
        try:
            if goal_watch.utc(datetime.fromisoformat(r["expires"])) <= now:
                continue
        except (ValueError, TypeError):
            continue
        state,current = _personal_snapshot(db, has_projects, r, now)
        if current is None:
            continue
        previous=goal_watch.view(db,r["id"])
        reason=f"当前登记完成 {current['done']}/{current['total']}、逾期 {current['overdue']}、未定 {current['undated']}。"
        record_ids=current["sourceIds"]
        old=previous["summary"]
        changed=old is not None and (old["sourceDigest"]!=current["sourceDigest"] or old["overdue"]!=current["overdue"])
        if old:
            stamp=datetime.fromisoformat(previous["checked"]).astimezone(life.BJ)
            reason+=f"上次后台检查 {stamp:%m-%d %H:%M}：完成 {old['done']}/{old['total']}。"
            if changed:reason+="记录或逾期状态已变化，以本次当前登记为准。"
        else:reason+="后台首次检查尚未完成。"
        if state=="completed":reason+="实际已全部完成，后台将自动结束。"
        rank=2.5 if current["overdue"] or state=="completed" or changed else 5
        title="目标复查 · "+_short(r["title"])
        card={"kind":"watch","title":title,"reason":reason,"refs":[{"kind":"goal","id":r["id"]}]+[{"kind":"task","id":i} for i in record_ids[:3]],"sourceCount":len(record_ids),"sourceIds":record_ids}
        cards.append((rank,r["next_due"] or "",card))
    return min(cards,key=lambda x:(x[0],x[1])) if cards else None
