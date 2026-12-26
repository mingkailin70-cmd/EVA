"""既有 entries 的来源元数据；不另造记忆库、不复制整条对话。"""
from datetime import datetime,timezone
class Conflict(ValueError):pass
def initialize(db):
 db.executescript("""
 CREATE TABLE IF NOT EXISTS memory_origin(
  entry_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, origin TEXT NOT NULL,
  source_session TEXT, source_message INTEGER, source_created TEXT, confirmed_at TEXT NOT NULL
 );
 CREATE TRIGGER IF NOT EXISTS memory_origin_removed AFTER DELETE ON entries WHEN OLD.kind='memory'
 BEGIN DELETE FROM memory_origin WHERE entry_id=OLD.id; END;
 CREATE TRIGGER IF NOT EXISTS memory_origin_changed AFTER UPDATE OF content ON entries
 WHEN OLD.kind='memory' AND OLD.content<>NEW.content
 BEGIN DELETE FROM memory_origin WHERE entry_id=OLD.id; END;
 """)
def record(db,eid,kind,origin,session=None,message=None):
 created=None
 if message is not None:
  row=db.execute("SELECT created FROM messages WHERE id=? AND session=? AND role='user'",(message,session)).fetchone()
  if not row:raise ValueError("source_message_missing")
  created=row[0]
 db.execute("INSERT OR REPLACE INTO memory_origin VALUES(?,?,?,?,?,?,?)",
            (eid,kind,origin,session,message,created,datetime.now(timezone.utc).isoformat()))
def get(db,eid):
 row=db.execute("SELECT kind,origin,source_session,source_message,source_created,confirmed_at FROM memory_origin WHERE entry_id=?",(eid,)).fetchone()
 if not row:return None
 return dict(zip(("kind","origin","source_session","source_message","source_created","confirmed_at"),tuple(row)))
def describe(db,eid):
 x=get(db,eid)
 if not x:return "既有保存条目，原始来源未记录"
 origin={"user_message":"用户确认原话","manual":"用户手动登记","corrected":"用户手动纠正"}.get(x["origin"],"本机确认")
 source=f" · 用户消息#{x['source_message']} · 原话时间 {x['source_created']} UTC" if x["source_message"] is not None else ""
 return f"{origin} · 记录#{eid}{source} · 确认 {x['confirmed_at']}"

