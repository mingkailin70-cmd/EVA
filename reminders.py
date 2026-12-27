"""后台到期入箱；不依赖模型、浏览器或网络。"""
from contextlib import closing
from datetime import datetime, timezone


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS reminder_inbox (
            entry_id INTEGER NOT NULL, due TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (entry_id, due)
        )
    """)


def collect(connect, now=None):
    cutoff = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    with closing(connect()) as db, db:
        db.execute("""
            INSERT OR IGNORE INTO reminder_inbox(entry_id, due)
            SELECT id, due FROM entries
            WHERE kind = 'task' AND done = 0 AND julianday(due) <= julianday(?)
        """, (cutoff,))


def pending(connect,now=None):
    cutoff=(now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    with closing(connect()) as db:
        return [dict(r) for r in db.execute("""
            SELECT id,content,due FROM (
            SELECT e.id, e.content, r.due FROM reminder_inbox r
            JOIN entries e ON e.id = r.entry_id AND e.due = r.due
            WHERE r.acknowledged = 0 AND e.done = 0 AND e.kind = 'task'
            UNION ALL SELECT -i.id, i.content, i.delivery FROM life_inbox i
            JOIN life_rules r ON r.id=i.rule_id WHERE i.seen=0
            ) WHERE julianday(due)<=julianday(?) ORDER BY julianday(due),id LIMIT 50
        """,(cutoff,))]


def acknowledge(connect, entry_id, due):
    with closing(connect()) as db, db:
        if entry_id < 0:
            # 取消规则后保留历史，不再确认旧未读实例。
            return bool(db.execute("""UPDATE life_inbox SET seen=1 WHERE id=? AND delivery=? AND seen=0
                AND EXISTS(SELECT 1 FROM life_rules WHERE id=life_inbox.rule_id)""",
                                   (-entry_id,due)).rowcount)
        return bool(db.execute("""
            UPDATE reminder_inbox SET acknowledged = 1 WHERE entry_id = ? AND due = ?
        """, (entry_id, due)).rowcount)
