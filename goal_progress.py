"""Read-only goal summary based on a single snapshot of linked tasks."""
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))


def _short(value):
    text = " ".join(value.split())
    return text if len(text) <= 64 else text[:63] + "…"


def progress(db, now):
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    own = not db.in_transaction
    if own:db.execute("BEGIN")
    try:
        return _progress(db,now)
    finally:
        if own:db.rollback()


def _progress(db, now):
    # 复用目标复查的完整性规则，避免关联缺失让分母变小并假报完成。
    import goal_watch
    valid=set(); unresolved=0
    notes=goal_watch.ordered_step_notes(db)
    # Personal summaries have no project grant. Exclude linked goals before
    # validation so neither their titles nor unresolved counts appear here.
    query = "SELECT id,total FROM goals WHERE stopped=0"
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_projects'").fetchone():
        query += " AND NOT EXISTS (SELECT 1 FROM goal_projects p WHERE p.goal_id=goals.id)"
    for gid,total in db.execute(query):
        state,data=goal_watch.snapshot(db,gid,now) if type(total) is int else ("source_changed",None)
        if data is None or state not in ("active","completed"):unresolved+=1
        else:valid.add(gid)
    warning=f"另有 {unresolved} 个活跃目标的关联步骤缺失或记录异常，待核；未计入已核实进度，不判定完成。"
    local = now.astimezone(BJ)
    today = local.date()
    header = f"目标进度 · {today}（北京时间）"
    rows = db.execute("""
        SELECT g.id, g.title, e.id, e.content, e.done, e.due
        FROM goals AS g
        JOIN goal_steps AS s ON s.goal_id=g.id
        JOIN entries AS e ON e.id=s.entry_id AND e.kind='task'
        WHERE g.stopped=0
        ORDER BY g.id DESC, e.id
    """)
    groups = {}
    total = completed = daily = daily_done = 0
    late, upcoming, undated, order_today = [], [], [], []
    for gid, title, eid, content, done, stamp in rows:
        if gid not in valid:continue
        counts = groups.setdefault(gid, [_short(title), 0, 0])
        counts[1] += int(bool(done))
        counts[2] += 1
        total += 1
        completed += int(bool(done))
        due = datetime.fromisoformat(stamp).astimezone(BJ) if stamp else None
        if due and due.date() == today:
            daily += 1
            daily_done += int(bool(done))
        if done:
            continue
        name = _short(content) if content.startswith(title+" · ") else f"{counts[0]} · {_short(content)}"
        if eid in notes:
            name=f"【{notes[eid]}】{name}"
            if due and due.date()==today:order_today.append((due,eid,name))
        if due is None:
            undated.append(name)
        else:
            (late if due < local else upcoming).append((due, eid, name))

    if not total:
        if unresolved:return header + "\n暂无已核实的活跃目标步骤。\n" + warning
        return header + "\n暂无可跟踪的目标步骤。"
    lines = [header, f"共 {len(groups)} 个目标，已完成 {completed}/{total} 步。"
             f"今日到期 {daily} 步，已完成 {daily_done} 步。"]
    ordered = sorted(groups.values(), key=lambda group: group[1] == group[2])
    for title, done, size in ordered[:10]:
        lines.append(f"• {title}  {done}/{size}" + ("（全部完成）" if done == size else ""))
    if len(groups) > 10:
        lines.append(f"另有 {len(groups)-10} 个目标未展开。")
    if unresolved:lines.append(warning)
    if completed == total and not unresolved:
        lines.append("全部完成，暂无剩余步骤。")
    shown=set()
    if late:
        due, eid, name = min(late)
        shown.add(eid)
        lines.append(f"已逾期 {len(late)} 步，最早到期 {due:%m-%d %H:%M} · {name}")
    if upcoming:
        due, eid, name = min(upcoming)
        shown.add(eid)
        day = "今天" if due.date() == today else due.strftime("%Y-%m-%d")
        lines.append(f"接下来：{day} {due:%H:%M} · {name}")
    if undated:
        lines.append(f"未定时间 {len(undated)} 步，例如 {undated[0]}")
    hidden=[row for row in order_today if row[1] not in shown]
    if hidden:
        due,_,name=min(hidden)
        lines.append(f"今日另有 {len(hidden)} 步待协调，例如 {due:%H:%M} · {name}")
    return "\n".join(lines)
