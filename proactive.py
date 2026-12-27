"""Local suggestion cards. No model, network, schedule writes or OS notifications."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from itertools import groupby

import life

KINDS = ("conflict", "overdue", "unscheduled")


def clock():
    return datetime.now(timezone.utc)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS proactive_cards (
        kind TEXT PRIMARY KEY, signature TEXT NOT NULL, created TEXT NOT NULL,
        seen INTEGER NOT NULL DEFAULT 0 CHECK(seen IN (0,1)))""")
    # 每个未来冲突时点仅留最近一次已读签名。过期清除，不保留任务正文。
    db.execute("""CREATE TABLE IF NOT EXISTS proactive_conflict_seen (
        slot TEXT PRIMARY KEY, signature TEXT NOT NULL)""")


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


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def _select_conflict(db, cutoff, horizon, migrate):
    """每次选一个尚未处理的时点；已读的首项不遮住后续冲突。"""
    legacy = db.execute("SELECT signature FROM proactive_cards WHERE kind='conflict' AND seen=1").fetchone()
    acknowledged = dict(db.execute("SELECT slot,signature FROM proactive_conflict_seen"))
    if legacy and legacy[0] in acknowledged.values():legacy=None
    selected=None
    # 与原有逻辑一致：只看未来已登记的单次待办，不推断活动时长。
    # ID、实际分钟和完整成员决定是否属于同一冲突；正文编辑不重复提醒。
    rows=db.execute("""SELECT id,content,due,created,strftime('%Y-%m-%d %H:%M',due) AS slot
        FROM entries WHERE kind='task' AND done=0 AND julianday(due)>=julianday(?)
        AND julianday(due)<julianday(?)
        ORDER BY slot,julianday(due),id""",(cutoff,horizon))
    for slot,group in groupby(rows,key=lambda row:row['slot']):
        preview=[]; count=0; members=[]
        for r in group:
            count+=1
            members.append((r["id"],r["created"]))
            if len(preview)<3:preview.append({k:r[k] for k in ("id","content","due","created")})
        if count<2:continue
        signature=_digest(["conflict-v2",slot,sorted(members)])
        if acknowledged.get(slot)==signature:continue
        # 旧版只记录前三项，<=3项的旧已读可精确继承。
        # >3项无法证明其未展示成员，升级时允许重新核对一次。
        if legacy and count<=3 and legacy[0]==_digest(["conflict",count,preview]):
            if migrate:
                db.execute("""INSERT INTO proactive_conflict_seen(slot,signature) VALUES(?,?)
                    ON CONFLICT(slot) DO UPDATE SET signature=excluded.signature""",(slot,signature))
            legacy=None
            if selected:return selected
            continue
        if selected is None:selected=dict(kind="conflict",signature=signature,title="同分钟提醒冲突",count=count,
                    sources=[dict(id=r["id"],due=r["due"],title=r["content"][:100]) for r in preview],
                    reason="建议先核对这些登记提醒，再决定日期。只提示同分钟，不判断实际忙闲。")
        if not migrate or not legacy:return selected
    return selected


def candidates(db, now, *, migrate=False):
    """At most one card per kind; at most 3 explicit source records/card."""
    cutoff = now.astimezone(timezone.utc).isoformat()
    horizon = (now.astimezone(life.BJ).replace(hour=0, minute=0, second=0, microsecond=0)
               + timedelta(days=2)).astimezone(timezone.utc).isoformat()
    base = " FROM entries WHERE kind='task' AND done=0 AND "
    conflict = _select_conflict(db,cutoff,horizon,migrate)
    specs = []
    for kind, title, where, args, reason in (
        ("overdue","逾期待办","julianday(due)<julianday(?)",(cutoff,),"建议先确认最早逾期事项是否仍需处理。"),
        ("unscheduled","未定时间待办","due IS NULL",(),"建议选一件安排时间，或保持未定。")):
        # 仅展示前三条，去重签名却必须包含全部成员，防止后排替换被吞掉。
        preview=[]; count=0; digest=hashlib.sha256()
        for r in db.execute("SELECT id,content,due,created"+base+where+
                            " ORDER BY julianday(due),id",args):
            row=dict(r);count+=1
            digest.update(json.dumps(row,ensure_ascii=False,sort_keys=True).encode()+b"\n")
            if count<=3:preview.append(row)
        if count:
            specs.append((kind,title,count,reason,preview,digest.hexdigest()))
    cards=[conflict] if conflict else []
    for kind,title,count,reason,rows,complete in specs:
        # 三条以内保留旧签名；更大的旧回执无法证明隐藏成员未变。
        signature=_digest([kind,count,rows]) if count<=3 else _digest([kind,"all-members-v2",count,complete])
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
            # 同分钟已读回执只存到该时点过去；重启不会再次提示未变冲突。
            db.execute("DELETE FROM proactive_conflict_seen WHERE slot<?",
                       (now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M"),))
            cards=candidates(db,now,migrate=True)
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


def dismiss(db, kind, signature, now=None):
    if kind not in KINDS or not isinstance(signature,str) or len(signature)!=64:
        raise ValueError()
    card=next((c for c in view(db,now)["cards"] if c["kind"]==kind and c["signature"]==signature),None)
    if not card:
        return False
    changed=bool(db.execute("UPDATE proactive_cards SET seen=1 WHERE kind=? AND signature=? AND seen=0",
                            (kind,signature)).rowcount)
    if changed and kind=="conflict":
        slot=db.execute("SELECT strftime('%Y-%m-%d %H:%M',?)",(card["sources"][0]["due"],)).fetchone()[0]
        db.execute("""INSERT INTO proactive_conflict_seen(slot,signature) VALUES(?,?)
            ON CONFLICT(slot) DO UPDATE SET signature=excluded.signature""",(slot,signature))
    return changed
