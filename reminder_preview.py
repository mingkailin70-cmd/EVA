"""Host validation and one-shot commit for a single local reminder."""
from datetime import datetime, timedelta, timezone
import re
import hashlib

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
    # SQLite julianday loses submillisecond precision. Use it only to narrow
    # candidates, then compare the actual instants before issuing a receipt.
    end=start+timedelta(minutes=1)
    padding=timedelta(milliseconds=1)
    rows=db.execute("""SELECT id,due FROM entries WHERE kind='task' AND done=0 AND content=?
        AND julianday(due) BETWEEN julianday(?) AND julianday(?)""",
        (title,(start-padding).isoformat(),(end+padding).isoformat()))
    matches=[]
    for key,stamp in rows:
        actual=datetime.fromisoformat(stamp)
        if actual.tzinfo is None:
            raise RuntimeError("cannot verify reminder time")
        if start<=actual<end and actual>now:
            matches.append((actual,key))
    if matches:
        actual,key=min(matches)
        return dict(state="already_exists",writes=0,id=key,
                    when=actual.astimezone(BJ).strftime("%Y-%m-%d %H:%M:%S"))
    stamp=utc.isoformat()
    key=db.execute("INSERT INTO entries(kind,content,due) VALUES ('task',?,?)",(title,stamp)).lastrowid
    row=db.execute("SELECT kind,content,due,done FROM entries WHERE id=?",(key,)).fetchone()
    if not row or tuple(row)!=("task",title,stamp,0):
        raise RuntimeError("reminder verification failed")
    return dict(state="created",writes=1,id=key,when=due.strftime("%Y-%m-%d %H:%M:%S"))

TIME_QUERY = re.compile(
    r"(?=.*(?:刚才|刚刚|提醒|那条|这条|定在|设在|定的|设的|到期))(?:请问|帮我确认一下)?(?:刚才|刚刚)?(?:的)?(?:那条|这条|那个|这个)?(?:提醒)?"
    r"(?:是|定在|设在|设置在|安排在|定的|设的)?(?:几点(?:钟)?|什么时候|什么时间|哪天)"
    r"(?:提醒我|提醒|响|到期)?(?:的|来着|呢)?[？?。]?"
)


def receipt_key(db, key):
    row=db.execute("SELECT content,due FROM entries WHERE id=? AND kind='task' AND done=0",(key,)).fetchone()
    if not row:
        return None
    return key, row[1], hashlib.sha256(row[0].encode()).digest()


def receipt_answer(db, binding, now):
    if binding and binding==receipt_key(db,binding[0]):
        due=datetime.fromisoformat(binding[1])
        if due>now:
            return f"这条提醒定在北京时间 {due.astimezone(BJ):%Y-%m-%d %H:%M:%S}。"
    return "这张回执已失效或提醒状态已变化，请刷新待办核对。"
