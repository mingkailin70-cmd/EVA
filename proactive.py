"""Local suggestion cards. No model, network, schedule writes or OS notifications."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json

import life

KINDS = ("conflict", "overdue", "unscheduled")


def clock():
    return datetime.now(timezone.utc)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS proactive_cards (
        kind TEXT PRIMARY KEY, signature TEXT NOT NULL, created TEXT NOT NULL,
        seen INTEGER NOT NULL DEFAULT 0 CHECK(seen IN (0,1)))""")


def enabled(db):
    return db.execute("SELECT 1 FROM life_settings WHERE name='proactive'").fetchone() is not None


def configure(db, value):
    if type(value) is not bool:
        raise ValueError()
    if value:
        db.execute("INSERT OR IGNORE INTO life_settings VALUES('proactive','1')")
    else:
        db.execute("DELETE FROM life_settings WHERE name='proactive'")
    return enabled(db)


def quiet(now):
    return not 7 <= now.astimezone(life.BJ).hour < 22


def candidates(db, now):
    """At most one card per kind. All counts from DB; at most 3 explicit source records/card."""
    cutoff = now.astimezone(timezone.utc).isoformat()
    horizon = (now.astimezone(life.BJ).replace(hour=0, minute=0, second=0, microsecond=0)
               + timedelta(days=2)).astimezone(timezone.utc).isoformat()
    base = " FROM entries WHERE kind='task' AND done=0 AND "
    utc_minute = "strftime('%Y-%m-%d %H:%M',due)"
    slot = db.execute(
        f"SELECT {utc_minute} AS slot, count(*) AS n" + base
        + f"julianday(due)>=julianday(?) AND julianday(due)<julianday(?) GROUP BY {utc_minute} "
          "HAVING count(*)>1 ORDER BY slot LIMIT 1", (cutoff,horizon)).fetchone()
    specs = []
    if slot:
        specs.append(("conflict", "同分钟提醒冲突", f"{utc_minute}=? AND julianday(due)>=julianday(?)",
                      (slot["slot"],cutoff), slot["n"], "请先核对两项登记提醒，再决定改期。仅提示同分钟，不判断实际忙闲。"))
    for kind, title, where, args, reason in (
        ("overdue","逾期待办","julianday(due)<julianday(?)",(cutoff,),"建议先确认最早逾期事项是否仍需处理。"),
        ("unscheduled","未定时间待办","due IS NULL",(),"建议选一件安排时间，或保持未定。")):
        count=db.execute("SELECT count(*)"+base+where,args).fetchone()[0]
        if count:
            specs.append((kind,title,where,args,count,reason))
    cards=[]
    for kind,title,where,args,count,reason in specs:
        rows=[dict(r) for r in db.execute("SELECT id,content,due,created"+base+where+
                                           " ORDER BY julianday(due),id LIMIT 3",args)]
        signature=hashlib.sha256(json.dumps([kind,count,rows],ensure_ascii=False,
                                             sort_keys=True).encode()).hexdigest()
        sources=[{"id":r["id"],"due":r["due"],"title":r["content"][:100]} for r in rows]
        cards.append({"kind":kind,"signature":signature,"title":title,"count":count,
                      "sources":sources,"reason":reason})
    return cards


def collect(connect, now=None):
    now=now or clock()
    if quiet(now):
        return
    with closing(connect()) as db:
        if not enabled(db):
            return
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not enabled(db):
                return
            cards=candidates(db,now)
            for kind in KINDS:
                if not any(c["kind"]==kind for c in cards):
                    db.execute("DELETE FROM proactive_cards WHERE kind=?",(kind,))
            for c in cards:
                db.execute("""INSERT INTO proactive_cards(kind,signature,created) VALUES(?,?,?)
                    ON CONFLICT(kind) DO UPDATE SET signature=excluded.signature,created=excluded.created,seen=0
                    WHERE proactive_cards.signature<>excluded.signature""",
                    (c["kind"],c["signature"],now.astimezone(timezone.utc).isoformat()))


def view(db, now=None):
    now=now or clock()
    on=enabled(db)
    result={"enabled":on,"quiet":quiet(now),"cards":[]}
    if not on or result["quiet"]:
        return result
    stored={r["kind"]:dict(r) for r in db.execute("SELECT * FROM proactive_cards WHERE seen=0")}
    for c in candidates(db,now):
        prior=stored.get(c["kind"])
        if prior and prior["signature"]==c["signature"]:
            result["cards"].append({**c,"created":prior["created"]})
    return result


def dismiss(db, kind, signature):
    if kind not in KINDS or not isinstance(signature,str) or len(signature)!=64:
        raise ValueError()
    if not any(c["kind"]==kind and c["signature"]==signature for c in view(db)["cards"]):
        return False
    return bool(db.execute("UPDATE proactive_cards SET seen=1 WHERE kind=? AND signature=? AND seen=0",
                           (kind,signature)).rowcount)
