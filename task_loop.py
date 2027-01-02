"""本机任务助手：检查重复提醒 → 建议错开 → 明确确认 → 条件更新并回读。"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time

import life
from tool_run import ToolRun

AGENDA_LIST="tasks.list"
AGENDA_CONFLICTS="tasks.conflicts"
AGENDA_MOVE="tasks.suggest_move"

BJ = timezone(timedelta(hours=8))
UTC = timezone.utc
MOVE_RECEIPT_TTL = 86400


@dataclass(frozen=True)
class Move:
    who: int
    title: str
    due: str
    target: str
    collisions: tuple


def _scope_bounds(scope, now):
    day = now.astimezone(BJ).replace(hour=0, minute=0, second=0, microsecond=0)
    start = day + timedelta(days=1) if scope == "明天" else now
    end = day + timedelta(days={"今天": 1, "明天": 2}.get(scope, 7))
    return start, end


def _minute(value):
    actual = datetime.fromisoformat(value) if isinstance(value, str) else value
    if actual.utcoffset() is None:
        raise ValueError("提醒时间缺少时区，无法核对冲突。")
    return actual.astimezone(UTC).replace(second=0, microsecond=0)


def pending_rows(db, scope, now, limit):
    """比较真实时刻而非 ISO 字符串，兼容已登记的非 UTC 时区。"""
    start, end = _scope_bounds(scope, now)
    return db.execute("""
        SELECT id, content, due FROM entries
        WHERE kind='task' AND done=0 AND julianday(due)>=julianday(?)
          AND julianday(due)<julianday(?) ORDER BY julianday(due),id LIMIT ?
    """, (start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat(), limit)).fetchall()


def _periodic_slots(db, scope, now):
    """使用原周期调度的实际送达时点；损坏记录不生成可执行改期。"""
    # 低层测试/无周期表的旧调用方不具备周期功能；正常宿主初始化 life_rules。
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='life_rules'").fetchone():
        return {}
    start, end = _scope_bounds(scope, now)
    slots = {}
    for rule in db.execute("SELECT * FROM life_rules ORDER BY id"):
        if not life.readable_rule(rule):
            raise ValueError("周期提醒记录异常，无法安全核对新时段。")
        for scheduled, delivered in life.occurrences(rule, now):
            if start <= delivered < end:
                slots.setdefault(_minute(delivered), []).append(
                    (rule["id"], rule["created"], scheduled.isoformat(), rule["label"]))
    return {key:tuple(values) for key,values in slots.items()}


def agenda_snapshot(rows,periodic):
    # 仅缓存真实任务与实际周期送达快照摘要，不缓存私人正文。
    return _digest(tuple(tuple(row) for row in rows),tuple((at.isoformat(),rules) for at,rules in sorted(periodic.items()))).hex()

def agenda_preview(db, scope, now, *, conflicts, receipt=False):
    """按已核准的范围读取同一份快照，不生成改期票据。"""
    if scope not in ("今天","明天","未来7天"):
        raise ValueError("scope")
    rows = pending_rows(db,scope,now,501)
    if len(rows)>500:
        note="待办超过 500 条，请缩小时间范围。"
        return (note,None) if receipt else note
    try:
        periodic=_periodic_slots(db,scope,now) if conflicts or receipt else {}
        snapshot=agenda_snapshot(rows,periodic) if receipt else None
    except ValueError:
        if conflicts:raise
        # 单次待办仍可读；周期记录损坏不得产生后续改期票据。
        periodic={};snapshot=None
    if conflicts:
        view,_=inspect_rows(rows,scope,periodic)
        note=view["text"]
        if "time" in view:
            note+=f"\n最早一组 {view['time']}，共 {view['together']} 条，包括 {view['other']}、{view['title']}。"
        return (note,snapshot) if receipt else note
    lines = [scope+"（北京时间，尚未到期的单次定时待办）"]
    for row in rows:
        when = datetime.fromisoformat(row[2]).astimezone(BJ)
        lines.append(f"{when:%m-%d %H:%M} · {row[1]}")
    if not rows:
        lines.append("该时段没有匹配的定时待办。")
    note="\n".join(lines)
    return (note,snapshot) if receipt else note


def inspect(db, scope, now):
    """只看提醒时间点，不推断活动时长。"""
    return inspect_rows(pending_rows(db, scope, now, 501), scope, _periodic_slots(db,scope,now))


def inspect_rows(rows, scope, periodic=None):
    view, context = _conflict_view(rows,scope,periodic or {})
    return _suggest_move(view,context)


def _conflict_view(rows, scope, periodic):
    if len(rows) > 500:
        return {"text": "范围内超过 500 条提醒，请缩小时间范围。", "coverageComplete": False}, None
    slots = {}
    for row in rows:
        slots.setdefault(_minute(row["due"]), []).append(tuple(row))
    clashes = [(minute,group) for minute,group in sorted(slots.items())
               if len(group) + len(periodic.get(minute,())) > 1]
    summary = f"{scope}有 {len(rows)} 条未到期提醒，{len(clashes)} 个时间点重叠。"
    if not clashes:
        return {"text": summary}, None
    # 一次只处理最早一组中的一项。先保留排在前面的提醒。
    minute, group = clashes[0]
    rules = periodic.get(minute, ())
    who, title, due = group[-1]
    old = datetime.fromisoformat(due).astimezone(BJ)
    view = {"text": summary, "time": old.strftime("%m-%d %H:%M"),
            "other": group[0][1] if len(group)>1 else "周期 · " + rules[0][3],
            "title": title, "taskId": who, "together": len(group)+len(rules)}
    # 保存可见的首项及同一时点的编号，避免在内存里缓存整批私密标题。
    snapshot = (group[0], tuple(row[0] for row in group), rules)
    return view,(slots,periodic,who,title,due,old,snapshot)


def _suggest_move(view, context):
    if context is None:return view,None
    slots,periodic,who,title,due,old,snapshot=context
    for step in range(1, 9):
        new = old + timedelta(minutes=15 * step)
        if new.date() != old.date() or new.hour >= 22:
            break
        target = new.astimezone(UTC).isoformat()
        if _minute(new) not in slots and _minute(new) not in periodic:
            view["newTime"] = new.strftime("%m-%d %H:%M")
            return view, Move(who, title, due, target, snapshot)
    view["text"] += " 两小时内没有合适的同日空位（只建议 22 点前的提醒）。"
    return view, None


class AgendaMoveStage:
    """Only invoked by TaskLoop.review after explicit scope selection."""
    def __init__(self, db, scope, at, current, expected=None):
        self.db,self.scope,self.at,self.current=db,scope,at,current
        self.expected=expected
        self._rows=self._periodic=self._context=self._view=self._move=None
        self._listed=self._conflicts=self._proposal=None
        self.guard()

    def guard(self):
        if not self.db.in_transaction or (self.current is not None and self.current(self.db) is not True):
            raise PermissionError("agenda_scope_changed")

    def steps(self):
        return {AGENDA_LIST:((),self._list),AGENDA_CONFLICTS:((AGENDA_LIST,),self._inspect),
                AGENDA_MOVE:((AGENDA_CONFLICTS,),self._suggest)}

    def _list(self):
        self.guard()
        if self._listed is not None:raise PermissionError("agenda_already_read")
        self._rows=pending_rows(self.db,self.scope,self.at,501)
        self._periodic=_periodic_slots(self.db,self.scope,self.at)
        if self.expected is not None and (len(self._rows)>500 or agenda_snapshot(self._rows,self._periodic)!=self.expected):
            raise PermissionError("agenda_read_snapshot_changed")
        self._listed=dict(state="read_only",count=min(len(self._rows),500),coverageComplete=len(self._rows)<=500,writes=0)
        return dict(self._listed)

    def _inspect(self, listed):
        self.guard()
        if self._listed is None or listed!=self._listed or self._conflicts is not None:
            raise PermissionError("agenda_dependency_changed")
        self._view,self._context=_conflict_view(self._rows,self.scope,self._periodic)
        self._conflicts=dict(state="read_only",conflictFound=self._context is not None,coverageComplete=self._listed["coverageComplete"],writes=0)
        return dict(self._conflicts)

    def _suggest(self, conflicts):
        self.guard()
        if self._conflicts is None or conflicts!=self._conflicts or self._proposal is not None:
            raise PermissionError("agenda_dependency_changed")
        self._view,self._move=_suggest_move(self._view,self._context)
        self._proposal=dict(state="await_confirmation" if self._move else "no_move",changes=int(self._move is not None),writes=0)
        return dict(self._proposal)

    def host_review(self):
        self.guard()
        if self._proposal is None:raise PermissionError("agenda_not_complete")
        return dict(self._view),self._move


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).digest()


def completion_options(rows):
    # 仅已明确读取的前20条，ID由真实记录产生，标题重名不推断。
    return [dict(id=row["id"],title=row["content"],due=datetime.fromisoformat(row["due"]).astimezone(BJ).strftime("%Y-%m-%d %H:%M")) for row in rows[:20]]

def completion_identity(db,rows):
    # SQLite可复用自增末尾ID，额外固定已展示记录的创建字段。
    ids=tuple(row["id"] for row in rows[:20])
    if not ids:return _digest(()).hex()
    records=db.execute("SELECT id,created FROM entries WHERE id IN ("+",".join("?" for _ in ids)+") ORDER BY id",ids).fetchall()
    return _digest(tuple(tuple(row) for row in records)).hex()

def completion_selection(db,scope,at,snapshot,task_id,expected_identity):
    rows=pending_rows(db,scope,at,501)
    if (len(rows)>500 or agenda_snapshot(rows,_periodic_slots(db,scope,at))!=snapshot
            or completion_identity(db,rows)!=expected_identity):
        raise PermissionError("task_read_snapshot_changed")
    row=next((r for r in rows[:20] if r["id"]==task_id),None)
    if row is None or db.execute("""SELECT 1 FROM goal_steps s JOIN goals g ON s.goal_id=g.id
                                      WHERE s.entry_id=? AND g.stopped=1""",(task_id,)).fetchone():
        raise PermissionError("task_selection_changed")
    return row

def _snapshot(db, task_id, token, done=0):
    row = db.execute("SELECT content, due, created FROM entries "
                     "WHERE id=? AND kind='task' AND done=?", (task_id,done)).fetchone()
    return _digest(token, task_id, *row) if row else None


def _record_move(db, session, token, task_id, now, done=0):
    # 只保存已提交操作的核对依据，不持久化确认权限、提议明文或任务正文。
    db.execute("""CREATE TABLE IF NOT EXISTS task_move_receipts(
        receipt BLOB PRIMARY KEY, task_id INTEGER NOT NULL,
        snapshot BLOB NOT NULL, expires REAL NOT NULL)""")
    db.execute("DELETE FROM task_move_receipts WHERE expires<=?", (now,))
    receipt = (_digest(session, token), task_id, _snapshot(db, task_id, token, done), now + MOVE_RECEIPT_TTL)
    db.execute("INSERT INTO task_move_receipts VALUES(?,?,?,?)", receipt)
    db.execute("DELETE FROM task_move_receipts WHERE rowid IN "
               "(SELECT rowid FROM task_move_receipts ORDER BY rowid DESC LIMIT -1 OFFSET 256)")
    # SQLite triggers can silently skip or alter an INSERT. Keep the task and
    # its recovery proof atomic even if retention or a trigger removed the row.
    if not db.execute("SELECT 1 FROM task_move_receipts WHERE receipt=? AND task_id=? "
                      "AND snapshot=? AND expires=?", receipt).fetchone() or (
            _snapshot(db, task_id, token, done) != receipt[2]):
        raise sqlite3.IntegrityError("reschedule receipt verification failed")


class TaskLoop:
    def __init__(self, connect, clock=time.monotonic, now=lambda: datetime.now(UTC)):
        self.connect, self.clock, self.now = connect, clock, now
        self.pending = {}
        self.lock = threading.Lock()

    def review(self, session, scope, *, at=None, current=None, expected=None):
        if scope not in ("今天", "明天", "未来7天", "未来七天"):
            raise ValueError("scope")
        with closing(self.connect()) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            stage=AgendaMoveStage(db,scope,at or self.now(),current,expected)
            steps=stage.steps()
            run=ToolRun(steps,steps,stage.guard)
            run.dispatch(run.plan([AGENDA_MOVE]))
            view,move=stage.host_review()
            view["toolReceipt"]=dict(completed=list(run.results),result=dict(run.results[AGENDA_MOVE]))
        if current is not None:
            with closing(self.connect()) as db:
                db.execute("BEGIN")
                if current(db) is not True:raise PermissionError("agenda_scope_changed")
        if move:
            with self.lock:
                t = self.clock()
                self.pending = {key:v for key,v in self.pending.items() if v[0] > t}
                if len(self.pending) >= 64:
                    self.pending.pop(next(iter(self.pending)))
                key = secrets.token_hex(24)
                self.pending[key] = (t+300, session, scope, move, current)
                view["proposal"] = key
        return view

    def _lookup_move(self, session, token, done=0):
        # 断线后相同请求只能查回执，不能重新执行；两次读使用同一快照。
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='task_move_receipts'").fetchone():
                return None
            # SQLite 的 REAL 列仍可存文本。拒绝损坏的回执与时钟回拨到提交前的查询。
            now = self.now().timestamp()
            row = db.execute("SELECT task_id,snapshot FROM task_move_receipts "
                             "WHERE receipt=? AND typeof(expires) IN ('real','integer') "
                             "AND expires>? AND expires<=? AND typeof(task_id)='integer' "
                             "AND typeof(snapshot)='blob' AND length(snapshot)=32",
                             (_digest(session, token), now, now + MOVE_RECEIPT_TTL)).fetchone()
            if row is None:
                return None
            if _snapshot(db, row[0], token, done) != row[1]:
                return {"state": "changed_since_commit", "writes": 0,
                        "error": "此前改期已提交，当前记录已变化。本次未重复修改，请刷新待办核对。"}
            return {"state": "already_verified", "writes": 0,
                    "error": "此前改期已提交，当前记录与提交结果一致。本次未重复修改。"}

    def completion_receipt(self,session,token):
        # 与改期共用原回执表，操作域分离且核对done=1。
        receipt=self._lookup_move(session,"complete:"+token,done=1)
        return dict(state=receipt["state"],writes=0) if receipt else None

    def complete_selected(self,db,session,token,scope,snapshot,task_id,at,expected_identity):
        if not db.in_transaction:raise PermissionError("task_transaction")
        row=completion_selection(db,scope,at,snapshot,task_id,expected_identity)
        n=db.execute("""UPDATE entries SET done=1
                        WHERE id=? AND kind='task' AND done=0 AND content=? AND due=?""",
                     (task_id,row["content"],row["due"])).rowcount
        if n!=1:raise sqlite3.IntegrityError("completion changed")
        import goal_watch
        goal_watch.entry_completed(db,task_id,at)
        token="complete:"+token
        if not db.execute("SELECT 1 FROM entries WHERE id=? AND kind='task' AND done=1 AND content=? AND due=?",
                          (task_id,row["content"],row["due"])).fetchone():
            raise sqlite3.IntegrityError("completion verification failed")
        _record_move(db,session,token,task_id,at.timestamp(),done=1)

    def decide(self, session, token, action):
        if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{48}", token):
            raise ValueError("token")
        if action == "status":
            # 只读核对必须早于取出提议，断线时原请求可能还在执行。
            receipt = self._lookup_move(session, token)
            if receipt is None:
                return {"state": "unverified", "writes": 0,
                        "text": "暂未查到有效回执，无法判断是否已改期。请稍后核对或刷新待办，勿重复提交。"}, 200
            return {"state": receipt["state"], "writes": 0, "text": receipt["error"]}, 200
        if action not in ("confirm", "dismiss"):
            raise ValueError("action")
        with self.lock:
            item = self.pending.get(token)
            if item and item[1] == session:
                expires, _, scope, move, scope_current = self.pending.pop(token)
        if not item or item[1] != session:
            receipt = self._lookup_move(session, token) if action == "confirm" else None
            return receipt or {"error": "方案不存在或已处理，请刷新待办核对。"}, 409
        if action == "dismiss":
            return {"state": "dismissed", "text": "已取消这份建议，未修改待办。", "writes":0}, 200

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # 聊天授权来自原草稿会话代际；在原写事务内再核，不另设权限。
            if scope_current is not None and scope_current(db) is not True:
                db.rollback()
                return {"state":"scope_invalid","error":"日程授权已变化，未改期。请重新查询。","writes":0},409
            # 确认后按最新数据重新计算，不能改成用户没看过的另一个时间。
            _, current = inspect(db, scope, self.now())
            if self.clock() >= expires or current != move:
                db.rollback()
                return {"error": "方案过期或提醒已变化，本次未修改。请核对新建议。",
                        "review": self.review(session, scope,current=scope_current)}, 409
            n = db.execute("""
                UPDATE entries SET due=?
                WHERE id=? AND kind='task' AND done=0 AND content=? AND due=?
            """, (move.target, move.who, move.title, move.due)).rowcount
            if n != 1 or not self._matches(db, move):
                raise sqlite3.IntegrityError("reschedule verification failed")
            _record_move(db, session, token, move.who, self.now().timestamp())

        with closing(self.connect()) as db:
            if not self._matches(db, move):
                return {"error": "提交后状态有变化，请刷新核对。"}, 409
        return {"state": "verified", "taskId": move.who, "due": move.target,"writes":1,
                "text": "已改期并回读核对。再次检查可以处理其他冲突。"}, 200

    @staticmethod
    def _matches(db, move):
        return bool(db.execute("""
            SELECT 1 FROM entries WHERE id=? AND kind='task' AND done=0
            AND content=? AND due=?
        """, (move.who, move.title, move.target)).fetchone())
