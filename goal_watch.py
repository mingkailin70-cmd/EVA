"""Explicit, bounded local goal progress checks. No model, reminders, external I/O or task writes."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
import json,hashlib,secrets,re
from itertools import groupby
from life import BJ
UTC=timezone.utc
MAX_CHECKS=7
MAX_ACTIVE=8
ACTIVE="active"

def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS goal_watches(
        goal_id INTEGER PRIMARY KEY, revision TEXT NOT NULL, state TEXT NOT NULL
        CHECK(state IN ('active','cancelled','completed','stopped','expired','source_changed')),
        started TEXT NOT NULL, expires TEXT NOT NULL, next_due TEXT, checked TEXT,
        checks INTEGER NOT NULL CHECK(checks BETWEEN 0 AND 7), summary TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS goal_watch_due ON goal_watches(state,next_due)")

def utc(now):
    if now.utcoffset() is None:raise ValueError("timezone required")
    return now.astimezone(UTC)

def eligible(now):
    local=utc(now).astimezone(BJ)
    if local.hour<7:return local.replace(hour=7,minute=0,second=0,microsecond=0).astimezone(UTC)
    if local.hour>=22:return (local+timedelta(days=1)).replace(hour=7,minute=0,second=0,microsecond=0).astimezone(UTC)
    return utc(now)

def following(now):
    return (utc(now).astimezone(BJ)+timedelta(days=1)).replace(hour=9,minute=0,second=0,microsecond=0).astimezone(UTC)

def snapshot(db,gid,now):
    g=db.execute("SELECT total,stopped FROM goals WHERE id=?",(gid,)).fetchone()
    if not g or g['stopped']:return 'stopped',None
    rows=db.execute("""SELECT e.id,e.done,e.due FROM goal_steps s JOIN entries e
        ON e.id=s.entry_id AND e.kind='task' WHERE s.goal_id=? ORDER BY e.id LIMIT 13""",(gid,)).fetchall()
    if not 1<=g['total']<=12 or len(rows)!=g['total']:return 'source_changed',None
    late=undated=done=0;values=[]
    try:
        for r in rows:
            d=utc(datetime.fromisoformat(r['due'])) if r['due'] is not None else None
            if r['done'] not in (0,1):return 'source_changed',None
            done+=r['done'];late+=int(not r['done'] and d is not None and d<now);undated+=int(not r['done'] and d is None)
            values.append([r['id'],r['done'],d.isoformat() if d else None])
    except (ValueError,TypeError):return 'source_changed',None
    digest=hashlib.sha256(json.dumps(values,separators=(',',':')).encode()).hexdigest()
    return ('completed' if done==g['total'] else ACTIVE),dict(total=g['total'],done=done,overdue=late,undated=undated,
        sourceIds=[v[0] for v in values],sourceDigest=digest)

def ordered_step_notes(db):
    """只有显式完整的步序编号才提示协调，不把次数、ID 或时间推断为依赖。"""
    if db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('goals','goal_steps')").fetchone()[0]!=2:
        return {}
    rows=db.execute("""SELECT g.id,g.title,g.total,e.id,e.content,e.done
        FROM goals g JOIN goal_steps s ON g.id=s.goal_id
        JOIN entries e ON s.entry_id=e.id AND e.kind='task'
        WHERE g.stopped=0 AND g.total BETWEEN 2 AND 12 ORDER BY g.id,e.id""")
    notes={}
    for _,group in groupby(rows,key=lambda row:row[0]):
        linked=list(group)
        title,total=linked[0][1:3]
        if type(total) is not int or len(linked)!=total or type(title) is not str:continue
        prefix=title+" · "
        ordered={}
        for _,_,_,eid,content,done in linked:
            if type(content) is not str or not content.startswith(prefix) or done not in (0,1):break
            match=re.fullmatch(r"第[ \t]*([1-9][0-9]?)[ \t]*/[ \t]*([1-9][0-9]?)[ \t]*步(?:[：:][ \t]*\S.*)?",content[len(prefix):])
            if not match or int(match[2])!=total or not 1<=int(match[1])<=total or int(match[1]) in ordered:break
            ordered[int(match[1])]=(eid,done)
        if len(ordered)!=total:continue
        first=None
        for ordinal,(eid,done) in sorted(ordered.items()):
            if done:continue
            if first is None:first=ordinal
            else:notes[eid]=f"前序第{first}步未完成，执行顺序待协调；不代表依赖"
    return notes


def view(db,gid):
    r=db.execute("SELECT * FROM goal_watches WHERE goal_id=?",(gid,)).fetchone()
    if not r:return None
    return {"state":r['state'],"revision":r['revision'],"started":r['started'],"expires":r['expires'],
            "nextDue":r['next_due'],"checked":r['checked'],"checks":r['checks'],
            "summary":json.loads(r['summary']) if r['summary'] else None}

def attention(db,owner,gid,now):
    # 个人日程的明确只读目标；已绑定项目须走另一套项目权限，不从此处扩大范围。
    import life
    if not life.allowed(db,owner) or type(gid) is not int or not 0<gid<2**63:
        raise PermissionError()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_projects'").fetchone():
        if db.execute("SELECT 1 FROM goal_projects WHERE goal_id=?",(gid,)).fetchone():
            raise PermissionError()
    state,source=snapshot(db,gid,now)
    if source is None:raise ValueError("goal_attention_source_unavailable")
    title=db.execute("SELECT title FROM goals WHERE id=?",(gid,)).fetchone()[0]
    watch=view(db,gid)
    previous=watch["summary"] if watch else None
    unchanged=bool(previous and watch["checks"]>=2 and previous.get("recordsChanged") is False
                   and previous.get("sincePreviousDone")==0 and previous.get("sourceDigest")==source["sourceDigest"])
    # 只描述最近两次登记快照，不把完成数量当作真实活动历史或持续停滞天数。
    evidence=dict(status="registered_unchanged" if unchanged else "not_established",
                  checked=watch["checked"] if watch else None,
                  checks=watch["checks"] if watch else 0,
                  watchState=watch["state"] if watch else None)
    if state=="completed":evidence["status"]="completed"
    priorities=[]
    for eid,content,due,done in db.execute("""SELECT e.id,e.content,e.due,e.done FROM goal_steps s
        JOIN entries e ON e.id=s.entry_id AND e.kind='task' WHERE s.goal_id=? ORDER BY e.id""",(gid,)):
        if done:continue
        at=utc(datetime.fromisoformat(due)) if due else None
        reason="undated" if at is None else "overdue" if at<now else "upcoming"
        rank=("overdue","undated","upcoming").index(reason)
        priorities.append((rank,at or now,eid,dict(id=eid,title=str(content)[:160],due=due,reason=reason)))
    priorities.sort(key=lambda row:row[:3])
    return dict(id=gid,title=title,state=state,progress=source,evidence=evidence,
                priorities=[row[3] for row in priorities])


def change(db,p,now):
    now=utc(now);gid=p.get('id');rev=p.get('revision')
    if set(p)!={'action','id','revision'} or type(gid) is not int or gid<=0 or (rev is not None and (type(rev) is not str or len(rev)!=32)):
        raise ValueError("复查请求不完整，请刷新。")
    old=view(db,gid)
    if p['action']=='watch_cancel':
        if not old or old['state']!=ACTIVE or old['revision']!=rev:raise ValueError("复查已变化，请刷新。")
        db.execute("UPDATE goal_watches SET state='cancelled',next_due=NULL WHERE goal_id=? AND revision=? AND state='active'",(gid,rev))
        return {"watch":view(db,gid)}
    if p['action']!='watch_start' or (old['revision'] if old else None)!=rev or (old and old['state']==ACTIVE):
        raise ValueError("复查已存在或变化，请刷新。")
    state,_=snapshot(db,gid,now)
    if state!=ACTIVE:raise ValueError("仅可跟踪完整且尚未完成的目标。")
    if db.execute("SELECT count(*) FROM goal_watches WHERE state='active'").fetchone()[0]>=MAX_ACTIVE:
        raise ValueError("最多跟踪8个目标；请先停止一个。")
    expires=now+timedelta(days=7)
    db.execute("""INSERT INTO goal_watches(goal_id,revision,state,started,expires,next_due,checked,checks,summary)
        VALUES(?,?,'active',?,?,?,NULL,0,NULL) ON CONFLICT(goal_id) DO UPDATE SET
        revision=excluded.revision,state=excluded.state,started=excluded.started,expires=excluded.expires,
        next_due=excluded.next_due,checked=NULL,checks=0,summary=NULL""",
        (gid,secrets.token_hex(16),now.isoformat(),expires.isoformat(),min(eligible(now),expires).isoformat()))
    return {"watch":view(db,gid)}

def stop_goal(db,gid):
    db.execute("UPDATE goal_watches SET state='stopped',next_due=NULL WHERE goal_id=? AND state='active'",(gid,))

def entry_completed(db,eid,now):
    # Only the user's explicit completion can wake the corresponding watch early.
    # Recheck actual total and all linked entries; no background task completion.
    r=db.execute("""SELECT w.goal_id FROM goal_watches w JOIN goal_steps s ON s.goal_id=w.goal_id
        WHERE s.entry_id=? AND w.state='active'""",(eid,)).fetchone()
    if r and snapshot(db,r[0],utc(now))[0]=='completed':
        db.execute("UPDATE goal_watches SET next_due=? WHERE goal_id=? AND state='active'",(utc(now).isoformat(),r[0]))

def collect(connect,now=None):
    now=utc(now or datetime.now(UTC));stamp=now.isoformat()
    sql="SELECT * FROM goal_watches WHERE state='active' AND next_due<=? ORDER BY next_due LIMIT 8"
    with closing(connect()) as db:
        # Idle loop: indexed lookup only, no transaction/write until a watched item is due.
        if not db.execute(sql,(stamp,)).fetchone():return
        with db:
            db.execute("BEGIN IMMEDIATE")
            for r in db.execute(sql,(stamp,)).fetchall():
                expiry=datetime.fromisoformat(r['expires'])
                key=(r['goal_id'],r['revision'])
                if now>=expiry:
                    db.execute("UPDATE goal_watches SET state='expired',next_due=NULL WHERE goal_id=? AND revision=? AND state='active'",key);continue
                state,data=snapshot(db,r['goal_id'],now)
                if state in ('stopped','source_changed'):
                    db.execute("UPDATE goal_watches SET state=?,next_due=NULL WHERE goal_id=? AND revision=? AND state='active'",(state,*key));continue
                if state==ACTIVE and eligible(now)>now:
                    db.execute("UPDATE goal_watches SET next_due=? WHERE goal_id=? AND revision=? AND state='active'",(min(eligible(now),expiry).isoformat(),*key));continue
                prev=json.loads(r['summary']) if r['summary'] else None
                data['sincePreviousDone']=data['done']-prev['done'] if prev else None
                data['recordsChanged']=data['sourceDigest']!=prev['sourceDigest'] if prev else None
                checks=r['checks']+1
                if checks>=MAX_CHECKS and state==ACTIVE:state='expired'
                next_due=min(following(now),expiry).isoformat() if state==ACTIVE else None
                db.execute("""UPDATE goal_watches SET state=?,next_due=?,checked=?,checks=?,summary=?
                    WHERE goal_id=? AND revision=? AND state='active'""",
                    (state,next_due,stamp,checks,json.dumps(data,separators=(',',':')),*key))
