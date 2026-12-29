"""Host validation and one-shot commit for a single local reminder."""
from datetime import datetime, timedelta, timezone
import re

BJ = timezone(timedelta(hours=8))
TOOL = "reminders.create"


def fields(query):
    if not isinstance(query,str) or not query.isprintable():
        raise ValueError("请核对提醒时间和内容。")
    m = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}(?::[0-9]{2})?) (.{1,400})",query)
    if not m or not m[2].strip() or m[2]!=m[2].strip():
        raise ValueError("请提供完整的提醒时间和事项。")
    due = datetime.fromisoformat(m[1]).replace(tzinfo=BJ)
    return due,m[2]


def describe(query):
    due,title=fields(query)
    return dict(when=due.strftime("%Y-%m-%d %H:%M:%S"),weekday="周"+"一二三四五六日"[due.weekday()],
                title=title,utc=due.astimezone(timezone.utc).isoformat())


def save(db, query, now):
    if not db.in_transaction:
        raise RuntimeError("transaction required")
    due,title=fields(query)
    if due<=now:
        raise ValueError("提醒时间已过，请重新指定。")
    utc=due.astimezone(timezone.utc)
    start=utc.replace(second=0,microsecond=0)
    existing=db.execute("""SELECT id,due FROM entries WHERE kind='task' AND done=0 AND content=?
        AND julianday(due)>=julianday(?) AND julianday(due)<julianday(?)
        AND julianday(due)>julianday(?) ORDER BY julianday(due),id LIMIT 1""",
        (title,start.isoformat(),(start+timedelta(minutes=1)).isoformat(),now.isoformat())).fetchone()
    if existing:
        actual=datetime.fromisoformat(existing[1])
        if actual.tzinfo is None or not (start<=actual<start+timedelta(minutes=1)) or actual<=now:
            raise RuntimeError("cannot verify reminder time")
        return dict(state="already_exists",writes=0,id=existing[0],
                    when=actual.astimezone(BJ).strftime("%Y-%m-%d %H:%M:%S"))
    stamp=utc.isoformat()
    key=db.execute("INSERT INTO entries(kind,content,due) VALUES ('task',?,?)",(title,stamp)).lastrowid
    row=db.execute("SELECT kind,content,due,done FROM entries WHERE id=?",(key,)).fetchone()
    if not row or tuple(row)!=("task",title,stamp,0):
        raise RuntimeError("reminder verification failed")
    return dict(state="created",writes=1,id=key,when=due.strftime("%Y-%m-%d %H:%M:%S"))
