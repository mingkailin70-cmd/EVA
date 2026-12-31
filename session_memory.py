"""临时记忆和聊天上下文的有效期。历史可见不等于允许再次送入模型。"""
from datetime import datetime, timedelta, timezone

def initialize(db):
    # 记忆失效后保留聊天记录，但不再把旧回复送给模型。
    db.executescript("""
    CREATE TABLE IF NOT EXISTS working_notes(
      session TEXT PRIMARY KEY, body TEXT NOT NULL, expires TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS history_floor(
      session TEXT PRIMARY KEY, last_id INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS context_expiry(
      session TEXT PRIMARY KEY, expires TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
 INSERT OR IGNORE INTO memory_acl_epoch SELECT session,1 FROM memory_access;
 CREATE TRIGGER IF NOT EXISTS memory_acl_added AFTER INSERT ON memory_access
 BEGIN INSERT INTO memory_acl_epoch VALUES(NEW.session,1) ON CONFLICT(session) DO UPDATE SET rev=rev+1; END;
 CREATE TRIGGER IF NOT EXISTS memory_acl_removed AFTER DELETE ON memory_access
 BEGIN INSERT INTO memory_acl_epoch VALUES(OLD.session,1) ON CONFLICT(session) DO UPDATE SET rev=rev+1; END;
    CREATE TRIGGER IF NOT EXISTS forget_context AFTER DELETE ON memory_access BEGIN
      INSERT OR REPLACE INTO history_floor SELECT OLD.session,coalesce(max(id),0)
        FROM messages WHERE session=OLD.session;
    END;
    CREATE TRIGGER IF NOT EXISTS revision_context AFTER UPDATE OF rev ON memory_revision BEGIN
      INSERT OR REPLACE INTO history_floor SELECT session,max(id) FROM messages
      WHERE session IN (SELECT session FROM memory_access) GROUP BY session;
    END;
    """)


def reset(db, owner):
    # 旧历史已被隔离，其到期时间不能再清掉后续的新对话。
    db.execute("DELETE FROM context_expiry WHERE session=?", (owner,))
    db.execute(
        "INSERT OR REPLACE INTO history_floor SELECT ?,coalesce(max(id),0) FROM messages WHERE session=?",
        (owner, owner),
    )


def _utc(value):
    # 旧库可能带任意时区偏移。无效或无时区的截止时间不能延长授权。
    try:
        when = datetime.fromisoformat(value) if isinstance(value, str) else value
        if isinstance(when, datetime) and when.tzinfo is not None:
            return when.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    return datetime.min.replace(tzinfo=timezone.utc)


def working(db, owner, now):
    row = db.execute(
        "SELECT body,expires FROM working_notes WHERE session=?", (owner,)
    ).fetchone()
    return row[0] if row and _utc(row[1]) > now else ""


def remember(db, owner, text, now):
    if len(text) > 400 or not text.isprintable():
        raise ValueError("临时信息限 400 字")

    reset(db, owner)
    if text:
        db.execute(
            "INSERT OR REPLACE INTO working_notes VALUES(?,?,?)",
            (owner, text, (now.astimezone(timezone.utc) + timedelta(hours=8)).isoformat()),
        )
        return "已记入当前会话，8 小时后失效。不会转入长期记忆。"
    db.execute("DELETE FROM working_notes WHERE session=?", (owner,))
    return "已清空当前会话临时信息并重置后续上下文。历史消息仍可查看。"


def purge(db, now):
    db.create_function("eva_deadline_utc", 1, lambda value: _utc(value).isoformat())
    stamp = now.astimezone(timezone.utc).isoformat()
    for row in db.execute(
        "SELECT session FROM working_notes WHERE eva_deadline_utc(expires)<=? "
        "UNION SELECT session FROM context_expiry WHERE eva_deadline_utc(expires)<=?",
        (stamp, stamp),
    ).fetchall():
        reset(db, row[0])
    db.execute("DELETE FROM working_notes WHERE eva_deadline_utc(expires)<=?", (stamp,))


def history(db, owner, now):
    deadlines = db.execute(
        "SELECT expires FROM working_notes WHERE session=? UNION ALL "
        "SELECT expires FROM context_expiry WHERE session=?", (owner, owner))
    if any(_utc(row[0]) <= now for row in deadlines):
        return []
    return [
        dict(r)
        for r in db.execute(
            """SELECT role,content FROM
      (SELECT id,role,content FROM messages WHERE session=? AND id>coalesce(
       (SELECT last_id FROM history_floor WHERE session=?),0) ORDER BY id DESC LIMIT 48)
       ORDER BY id""",
            (owner, owner),
        )
    ]


def epoch(db, session):
    # 同一时刻替换临时信息时，到期时间可能相同。快照仅在内存中比较。
    return tuple(
        db.execute(
            """SELECT (SELECT rev FROM memory_revision WHERE id=1),
      EXISTS(SELECT 1 FROM memory_access WHERE session=?),
      (SELECT expires FROM working_notes WHERE session=?),
      (SELECT body FROM working_notes WHERE session=?),
      (SELECT last_id FROM history_floor WHERE session=?),
      coalesce((SELECT rev FROM memory_acl_epoch WHERE session=?),0)""",
            (session, session, session, session, session),
        ).fetchone()
    )


def expires(db, memories, *, now=None, owner=None):
    if not memories:
        return None
    import profile_local
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    marks = ",".join("?" for _ in memories)
    # 同一句话在过期重述、纠正后可能有多个版本，不能用旧记录的
    # 截止时间否决本次确认。缺少任何有效原文则立即使快照失效。
    rows = db.execute(f"""
        SELECT e.content,e.review_at FROM entries e
        LEFT JOIN profile_current c ON c.slot=({profile_local._slot_sql('e.content')})
        WHERE e.kind='memory' AND e.content IN ({marks})
          AND (c.slot IS NULL OR c.entry_id=e.id)
          AND (? IS NULL OR EXISTS(SELECT 1 FROM memory_access WHERE session=?))
    """, (*memories, owner, owner))
    missing, deadlines = set(memories), []
    for text, until in rows:
        if not text.strip():
            continue
        if until is not None:
            try:
                end = datetime.fromisoformat(until)
            except (TypeError, ValueError):
                continue
            if end.tzinfo is None or end <= now:
                continue
            deadlines.append(end.astimezone(timezone.utc).isoformat())
        missing.discard(text)
    return now.isoformat() if missing else min(deadlines, default=None)


def chat_snapshot(db, owner, memories, note, history, now):
    """把本轮实际引用的有效期和授权版本固定在同一个读取事务内。"""
    before = epoch(db, owner)
    deadlines = [expires(db, memories, now=now, owner=owner)]
    if note:
        deadlines.append(before[2])
    if history:
        row = db.execute("SELECT expires FROM context_expiry WHERE session=?", (owner,)).fetchone()
        if row:
            deadlines.append(row[0])
    end = min((_utc(v).isoformat() for v in deadlines if v is not None), default=None)
    guarded = bool(note or memories or (history and (before[1] or end)))
    return before, end, guarded


def chat_valid(db, owner, snapshot, now):
    before, end, guarded = snapshot
    if not guarded:
        return True
    return (end is None or now < _utc(end)) and epoch(db, owner) == before


def protect(db, owner, before, end, now):
    if epoch(db, owner) != before or (end is not None and _utc(end) <= now):
        reset(db, owner)
    elif end:
        db.create_function("eva_deadline_utc", 1, lambda value: _utc(value).isoformat())
        db.execute(
            """INSERT INTO context_expiry VALUES(?,?) ON CONFLICT(session)
          DO UPDATE SET expires=min(eva_deadline_utc(expires),excluded.expires)""",
            (owner, _utc(end).isoformat()),
        )
