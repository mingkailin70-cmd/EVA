"""User-confirmed, bounded procedural feedback, not memories or executable skills."""
import base64, hashlib, hmac, json, secrets, sqlite3, time
from datetime import datetime,timezone
import unicodedata

TOOLS=("tasks.list","tasks.conflicts")
LABELS={"tasks.list":"优先查看所选日程待办列表","tasks.conflicts":"优先核对所选日程同分钟冲突"}
REVIEWS=("project-agenda-review","personal-project-agenda-review")
ALL_TOOLS=TOOLS+("memory.recall","project.summary_counts","project.preview_records")
_SECRET=secrets.token_bytes(32)


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS experience_revision(id INTEGER PRIMARY KEY CHECK(id=1),rev INTEGER NOT NULL);
      INSERT OR IGNORE INTO experience_revision VALUES(1,0);
      -- Short-lived one-time receipt tombstone; no feedback content or executable rule.
      CREATE TABLE IF NOT EXISTS experience_consumed(owner TEXT NOT NULL, request_id TEXT NOT NULL,
        expires INTEGER NOT NULL, PRIMARY KEY(owner,request_id));
      CREATE TABLE IF NOT EXISTS experience_feedback(
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, request_id TEXT NOT NULL,
        project TEXT NOT NULL, generation TEXT NOT NULL, goal TEXT NOT NULL,
        scope TEXT NOT NULL, question_sha TEXT NOT NULL, topics TEXT NOT NULL,
        result_state TEXT NOT NULL, tools TEXT NOT NULL, tool_errors TEXT NOT NULL, completed_at TEXT NOT NULL,
        rating TEXT NOT NULL, reason TEXT NOT NULL, preferred_tool TEXT, active INTEGER NOT NULL DEFAULT 0,
        version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL,
        UNIQUE(owner,request_id));
      CREATE TRIGGER IF NOT EXISTS experience_add AFTER INSERT ON experience_feedback
        BEGIN UPDATE experience_revision SET rev=rev+1; END;
      CREATE TRIGGER IF NOT EXISTS experience_change AFTER UPDATE ON experience_feedback
        BEGIN UPDATE experience_revision SET rev=rev+1; END;
      CREATE TRIGGER IF NOT EXISTS experience_remove AFTER DELETE ON experience_feedback
        BEGIN UPDATE experience_revision SET rev=rev+1; END;
    """)


def utc():return datetime.now(timezone.utc).isoformat()


def question_key(question):
    q="".join(unicodedata.normalize("NFKC",question).casefold().split())
    groups={"project":("项目","复盘"),"schedule":("日程","提醒","待办"),"conflict":("冲突","分歧","重叠"),
            "list":("数量","列表","列出","清单"),"next":("下一步","建议","安排")}
    return hashlib.sha256(q.encode()).hexdigest(),[k for k,v in groups.items() if any(t in q for t in v)]


def _encode(b):return base64.urlsafe_b64encode(b).decode().rstrip("=")
def _decode(t):return base64.urlsafe_b64decode(t+"="*(-len(t)%4))


def offer(owner,rid,binding,body,acl_epoch):
    """Only called by GoalHost on actual read-only completion, prior to guarded send."""
    if (binding.goal not in REVIEWS or not getattr(binding.project,"managed",False)
            or body.get("state")!="read_only" or body.get("completion") not in
            ("registered_personal_project_review","registered_project_agenda_review")):
        return None
    observed=[x["tool"] for x in body.get("observations",[]) if x.get("tool") in ALL_TOOLS]
    if not observed:return None
    actual_errors=[{"tool":e["tool"],"state":e["state"]} for e in body.get("toolErrors",[])
                   if e.get("tool") in TOOLS and e.get("state") in ("read_unavailable","coverage_incomplete")]
    key,topics=question_key(binding.question)
    payload=dict(owner=owner,rid=rid,project=binding.project.key,generation=binding.generation,
                 goal=binding.goal,scope=binding.scope,question_sha=key,topics=topics,
                 result_state="read_only_completed",tools=observed,tool_errors=actual_errors,
                 completed_at=utc(),acl_epoch=acl_epoch,expires=int(time.time())+900)
    raw=json.dumps(payload,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode()
    return _encode(raw)+"."+_encode(hmac.digest(_SECRET,raw,"sha256"))


def open_offer(token,owner):
    if not isinstance(token,str) or not 1<=len(token)<=4096:raise ValueError("feedback token")
    try:
        a,b=token.split(".")
        raw,signature=_decode(a),_decode(b)
        if _encode(raw)!=a or _encode(signature)!=b:raise ValueError()
        if not hmac.compare_digest(signature,hmac.digest(_SECRET,raw,"sha256")):raise ValueError()
        data=json.loads(raw)
        if data["owner"]!=owner or time.time()>=data["expires"]:raise ValueError()
        return data
    except (ValueError,KeyError,TypeError,UnicodeError):
        raise ValueError("反馈回执无效或已过期。") from None


def _rating(rating,reason):
    if rating not in ("correct","incorrect") or not isinstance(reason,str) or not 1<=len(reason.strip())<=160:
        raise ValueError("请选择正确/不正确并填写1–160字理由。")
    return rating,reason.strip()


def limit(db,owner):
    return db.execute("SELECT count(*) FROM experience_feedback WHERE owner=?",(owner,)).fetchone()[0]<50


def save(db,owner,data,rating,reason):
    rating,reason=_rating(rating,reason)
    if not limit(db,owner):raise ValueError("最多保留50条反馈，请先删除旧记录。")
    try:
        now=int(time.time())
        if now>=data["expires"]:raise ValueError("反馈回执已过期。")
        db.execute("DELETE FROM experience_consumed WHERE expires<=?",(now,))
        db.execute("INSERT INTO experience_consumed VALUES(?,?,?)",(owner,data["rid"],data["expires"]))
        eid=db.execute("""INSERT INTO experience_feedback(owner,request_id,project,generation,goal,scope,
            question_sha,topics,result_state,tools,tool_errors,completed_at,rating,reason,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (owner,data["rid"],data["project"],data["generation"],data["goal"],data["scope"],data["question_sha"],
             json.dumps(data["topics"]),data["result_state"],json.dumps(data["tools"]),json.dumps(data["tool_errors"]),
             data["completed_at"],rating,reason,utc())).lastrowid
    except sqlite3.IntegrityError:
        raise ValueError("本次反馈已保存，请在列表中纠正。") from None
    return eid


def rows(db,owner):
    out=[]
    for row in db.execute("""SELECT id,request_id,project,generation,goal,scope,result_state,tools,tool_errors,completed_at,rating,reason,
        preferred_tool,active,version,updated_at FROM experience_feedback WHERE owner=? ORDER BY id DESC""",(owner,)):
        x=dict(row);x["tools"]=json.loads(x["tools"]);x["tool_errors"]=json.loads(x["tool_errors"]);x["active"]=bool(x["active"])
        out.append(x)
    return out


def current(db,owner,eid,version):
    if type(eid) is not int or type(version) is not int:raise ValueError()
    row=db.execute("SELECT * FROM experience_feedback WHERE id=? AND owner=? AND version=?",(eid,owner,version)).fetchone()
    if not row:raise ValueError("经验已变更，请刷新后重试。")
    return row


def correct(db,owner,eid,version,rating,reason):
    current(db,owner,eid,version);rating,reason=_rating(rating,reason)
    db.execute("""UPDATE experience_feedback SET rating=?,reason=?,preferred_tool=NULL,active=0,
        version=version+1,updated_at=? WHERE id=? AND owner=?""",(rating,reason,utc(),eid,owner))


def activate(db,owner,eid,version,tool):
    current(db,owner,eid,version)
    if tool not in TOOLS:raise ValueError("仅可选择已有只读工具建议。")
    db.execute("""UPDATE experience_feedback SET preferred_tool=?,active=1,version=version+1,
        updated_at=? WHERE id=? AND owner=?""",(tool,utc(),eid,owner))


def revoke(db,owner,eid,version,delete=False):
    current(db,owner,eid,version)
    if delete:db.execute("DELETE FROM experience_feedback WHERE id=? AND owner=?",(eid,owner))
    else:db.execute("UPDATE experience_feedback SET active=0,version=version+1,updated_at=? WHERE id=? AND owner=?",(utc(),eid,owner))


def recall(db,owner,binding):
    """Bound to current owner+registered project generation+goal+date scope; no raw feedback/reason for model."""
    if not getattr(binding,"use_experience",False) or not getattr(binding.project,"managed",False):
        return None,None
    key,topics=question_key(binding.question)
    candidates=[]
    for row in db.execute("""SELECT id,question_sha,topics,preferred_tool,request_id,completed_at,updated_at
      FROM experience_feedback WHERE owner=? AND project=? AND generation=? AND goal=? AND scope=? AND active=1""",
      (owner,binding.project.key,binding.generation,binding.goal,binding.scope)):
        previous=set(json.loads(row["topics"]));now=set(topics)
        exact=row["question_sha"]==key
        similar=all(x in previous&now for x in ("project","schedule")) and len(previous&now)>=3 and len(previous&now)/len(previous|now)>=.75
        if (exact or similar) and row["preferred_tool"] in TOOLS:candidates.append((row,exact))
    if not candidates:return None,None
    # An exact antecedent has priority. Conflicting equally relevant explicit rules may not be auto-resolved.
    pool=[x for x in candidates if x[1]] or candidates
    if len({x[0]["preferred_tool"] for x in pool})!=1:
        return None,{"state":"conflict","note":"同类本人确认经验互相冲突，本次不自动采用。"}
    row,exact=max(pool,key=lambda x:(x[0]["updated_at"],x[0]["id"]))
    tool=row["preferred_tool"]
    return {"preferredTool":tool,"kind":"user_confirmed_procedure"}, {
        "state":"considered","id":row["id"],"sourceRequest":row["request_id"],"sourceTime":row["completed_at"],
        "confirmedAt":row["updated_at"],"match":"exact" if exact else "similar_topics",
        "label":LABELS[tool],"note":"仅为本人明确确认的流程建议，不能替代实际观察或授予权限。"}
