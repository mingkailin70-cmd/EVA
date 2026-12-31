"""后台到期入箱；不依赖模型、浏览器或网络。"""
from contextlib import closing
from datetime import datetime, timezone
import re


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS reminder_inbox (
            entry_id INTEGER NOT NULL, due TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (entry_id, due)
        )
    """)


def same_due(a,b):
    # 保留原始回执键；仅将完整带时区的同一瞬间视为相等。
    if not isinstance(a,str) or not isinstance(b,str):return False
    if a==b:return True
    if any(re.search(r"[.,]\d{7}",v) for v in (a,b)):return False
    try:
        left,right=(datetime.fromisoformat(v) for v in (a,b))
        return left.tzinfo is not None and right.tzinfo is not None and left==right
    except ValueError:return False


def bind_due_comparison(db):
    db.create_function("same_reminder_due",2,same_due,deterministic=True)


# 单个当前任务只出现一次；历史等价回执有一条已读即不再出现。
UNREAD_TASK = """e.kind='task' AND e.done=0
    AND EXISTS(SELECT 1 FROM reminder_inbox r WHERE r.entry_id=e.id
        AND same_reminder_due(r.due,e.due) AND r.acknowledged=0)
    AND NOT EXISTS(SELECT 1 FROM reminder_inbox r WHERE r.entry_id=e.id
        AND same_reminder_due(r.due,e.due) AND r.acknowledged=1)"""


def collect(connect, now=None):
    cutoff = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    with closing(connect()) as db, db:
        bind_due_comparison(db)
        db.execute("""
            INSERT OR IGNORE INTO reminder_inbox(entry_id, due)
            SELECT e.id, e.due FROM entries e
            WHERE e.kind = 'task' AND e.done = 0 AND julianday(e.due) <= julianday(?)
              AND NOT EXISTS(SELECT 1 FROM reminder_inbox r WHERE r.entry_id=e.id
                  AND same_reminder_due(r.due,e.due))
        """, (cutoff,))


def pending(connect,now=None):
    cutoff=(now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    with closing(connect()) as db:
        bind_due_comparison(db)
        return [dict(r) for r in db.execute(f"""
            SELECT id,content,due FROM (
            SELECT e.id, e.content, e.due FROM entries e WHERE {UNREAD_TASK}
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
        bind_due_comparison(db)
        # A stale client must not consume an occurrence after the live task
        # changed. Serialize eligibility, alias updates and readback together.
        db.execute("BEGIN IMMEDIATE")
        args = (entry_id, due)
        if not db.execute(f"""SELECT 1 FROM entries e
                WHERE e.id=? AND same_reminder_due(e.due,?) AND {UNREAD_TASK}""", args).fetchone():
            return False
        changed = db.execute("""
            UPDATE reminder_inbox SET acknowledged = 1
            WHERE entry_id = ? AND same_reminder_due(due,?) AND acknowledged=0
        """, args).rowcount
        verified = db.execute("""SELECT 1 FROM entries e
            JOIN reminder_inbox r ON r.entry_id=e.id AND same_reminder_due(r.due,e.due)
            WHERE e.id=? AND same_reminder_due(e.due,?) AND e.kind='task' AND e.done=0
            GROUP BY e.id HAVING count(*)=? AND sum(r.acknowledged=1)=?""",
            (*args, changed, changed)).fetchone()
        if not changed or not verified:
            db.rollback()
            return False
        return True
