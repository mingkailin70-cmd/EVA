"""Read-only goal summary based on a single snapshot of linked tasks."""
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))


def _short(value):
    text = " ".join(value.split())
    return text if len(text) <= 64 else text[:63] + "…"


def progress(db, now):
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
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
    late, upcoming, undated = [], [], []
    for gid, title, eid, content, done, stamp in rows:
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
        if due is None:
            undated.append(name)
        else:
            (late if due < local else upcoming).append((due, eid, name))

    if not total:
        return header + "\n暂无可跟踪的目标步骤。"
    lines = [header, f"共 {len(groups)} 个目标，已完成 {completed}/{total} 步。"
             f"今日到期 {daily} 步，已完成 {daily_done} 步。"]
    ordered = sorted(groups.values(), key=lambda group: group[1] == group[2])
    for title, done, size in ordered[:10]:
        lines.append(f"• {title}  {done}/{size}" + ("（全部完成）" if done == size else ""))
    if len(groups) > 10:
        lines.append(f"另有 {len(groups)-10} 个目标未展开。")
    if completed == total:
        lines.append("全部完成，暂无剩余步骤。")
    if late:
        due, _, name = min(late)
        lines.append(f"已逾期 {len(late)} 步，最早到期 {due:%m-%d %H:%M} · {name}")
    if upcoming:
        due, _, name = min(upcoming)
        day = "今天" if due.date() == today else due.strftime("%Y-%m-%d")
        lines.append(f"接下来：{day} {due:%H:%M} · {name}")
    if undated:
        lines.append(f"未定时间 {len(undated)} 步，例如 {undated[0]}")
    return "\n".join(lines)
