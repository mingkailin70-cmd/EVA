"""仅供隔离宿主使用。项目归属只在创建目标时另行确认，不推断历史记录。"""
from contextlib import closing, contextmanager
from threading import Lock, Timer
import secrets
import sqlite3
import json
import project_goal_sources as project_sources
import time

import goals_local
import reschedule
import goal_watch
from datetime import datetime, timedelta, timezone


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS goal_projects(
        goal_id INTEGER PRIMARY KEY REFERENCES goals(id) ON DELETE CASCADE,
        owner TEXT NOT NULL, project TEXT NOT NULL, generation TEXT NOT NULL, evidence TEXT)""")
    if not any(row[1]=="evidence" for row in db.execute("PRAGMA table_info(goal_projects)")):
        db.execute("ALTER TABLE goal_projects ADD COLUMN evidence TEXT")


class ProjectGoals:
    ttl = 300

    def __init__(self, projects, connect, access):
        self.projects, self.connect, self.access = projects, connect, access
        self.pending = {}
        self.pairs = {}
        self.closed = False
        self.lock = Lock()

    @contextmanager
    def _scope(self, owner, project):
        # 仅业务库写入。项目库短暂保留写锁，防止另一进程在核对后替换登记。
        with self.projects.lock, closing(self.projects.connect()) as registry:
            registry.execute("BEGIN IMMEDIATE")
            row = registry.execute("""SELECT p.name,p.gen FROM projects p
                JOIN project_selection s ON s.owner=p.owner AND s.project=p.id
                WHERE p.owner=? AND p.id=?""", (owner, project)).fetchone()
            if not row:
                raise PermissionError()
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                epoch = self.access(db, owner)
                if type(epoch) not in (int, str) or not epoch:
                    raise PermissionError()
                yield db, row[0], row[1], epoch

    @staticmethod
    def _retire(owner, pending):
        pending[8].cancel()
        # 废票不得恢复；观察连接和底层票一起释放。
        try:
            return goals_local.change(None, dict(action="cancel_goal", session=owner, token=pending[5]), None)
        finally:
            pending[6].close()

    def _expire(self, owner, nonce):
        with self.lock:
            old = self.pending.get(owner)
            if old and old[1] == nonce:
                self._retire(owner, self.pending.pop(owner))

    def close(self):
        with self.lock:
            self.closed = True
            for owner, pending in self.pending.items():
                self._retire(owner,pending)
            self.pending.clear()
            for owner in list(self.pairs):
                self._drop_pair(owner)

    def preview(self, owner, project, spec, now, *, evidence=None):
        with self.lock:
            if self.closed:raise PermissionError()
            for k,pending in list(self.pending.items()):
                if pending[0]<=time.monotonic() or k==owner:
                    del self.pending[k]
                    self._retire(k,pending)
            if spec.get("action") != "preview" or "session" in spec:
                raise ValueError()
            if len(self.pending)>=128:raise PermissionError()
            observer=None;token=None
            try:
                with self._scope(owner, project) as (db, name, generation, epoch):
                    # 同一只读连接比较版本，持有项目库写锁时核对。
                    # 任意项目库提交都使票据保守失效，不需迁移旧数据。
                    observer=sqlite3.connect(self.projects.path.resolve().as_uri()+"?mode=ro",
                                             uri=True,timeout=2,check_same_thread=False)
                    version=observer.execute("PRAGMA data_version").fetchone()[0]
                    persisted=None
                    if evidence is not None:
                        if type(evidence) is not project_sources.GoalSourceBinding:raise PermissionError()
                        _,_,catalog=self.projects.source_catalog(owner)
                        persisted=evidence.encode_for(project,generation,catalog["files"])
                    result=goals_local.change(db, dict(spec, session=owner), now)
                    token=result.pop("token")
                    nonce=secrets.token_urlsafe(24)
                timer = Timer(self.ttl, self._expire, (owner, nonce))
                timer.daemon = True
                timer.start()
                self.pending[owner]=(time.monotonic()+self.ttl,nonce,project,generation,epoch,token,observer,version,timer,persisted)
                return dict(result,project=project,projectName=name,nonce=nonce)
            except Exception:
                if token is not None:
                    goals_local.change(None,dict(action="cancel_goal",session=owner,token=token),now)
                if observer is not None:observer.close()
                raise

    def decide(self, owner, nonce, *, confirm, now, commit_guard=None):
        # 浏览器不能补填归属、原始目标票据或内容。
        with self.lock:
            if self.closed:raise PermissionError()
            pending = self.pending.get(owner)
            if not pending or pending[1] != nonce or type(confirm) is not bool:
                raise PermissionError()
            del self.pending[owner]
        end, _, project, generation, epoch, token, observer, version, timer, persisted = pending
        timer.cancel()
        if not confirm:
            return self._retire(owner,pending)
        try:
            if persisted is not None and commit_guard is None:
                raise PermissionError()
            with self._scope(owner, project) as (db, _, actual, grant):
                if (actual != generation or grant != epoch or time.monotonic() >= end
                        or observer.execute("PRAGMA data_version").fetchone()[0]!=version):
                    raise PermissionError()
                if commit_guard is not None: commit_guard()
                result = goals_local.change(db, dict(action="confirm", session=owner, token=token), now)
                db.execute("INSERT INTO goal_projects(goal_id,owner,project,generation,evidence) VALUES(?,?,?,?,?)",
                           (result["id"], owner, project, generation, persisted))
                if commit_guard is not None: commit_guard()
                return result
        finally:
            self._retire(owner,pending)

    def linked(self, owner, project):
        # 只返回已获授权且版本仍一致的关联。历史目标仍属于个人日程。
        with self._scope(owner, project) as (db, _, generation, _):
            return [r[0] for r in db.execute("""SELECT b.goal_id FROM goal_projects b
                JOIN goals g ON g.id=b.goal_id WHERE g.stopped=0 AND b.owner=?
                AND b.project=? AND b.generation=? ORDER BY b.goal_id""",
                (owner, project, generation))]

    @staticmethod
    def _source_view(project,generation,entry,original,evidence,goal_id):
        if evidence is None:return {"state":"legacy"}
        try:
            return dict(project_sources.status(evidence,project,generation,entry["root"],
                                               json.loads(entry["manifest"]),original=original),
                        goalId=goal_id)
        except (ValueError,TypeError,KeyError,OSError):
            return {"state":"stale","goalId":goal_id}

    def source_status(self,owner,project,goal_id):
        """Only the currently authorized project owner may inspect historical bindings."""
        if type(goal_id) is not int or goal_id<1 or self.closed:
            return {"state":"revoked"}
        try:
            with self._scope(owner,project) as (db,_,generation,_):
                row=db.execute("""SELECT b.generation,b.evidence FROM goal_projects b
                    JOIN goals g ON g.id=b.goal_id
                    WHERE b.goal_id=? AND b.owner=? AND b.project=?""",
                    (goal_id,owner,project)).fetchone()
                if not row:return {"state":"revoked"}
                # 读取当前登记元数据，不调用原文查询或重新索引。
                with closing(self.projects.connect(True)) as registry:
                    entry=self.projects._row(registry,owner,project)
                    return self._source_view(project,generation,entry,*row,goal_id)
        except PermissionError:
            return {"state":"revoked"}

    def source_statuses(self,owner,project):
        """Bounded current-project follow-up list, including old generations."""
        if self.closed:return {"state":"revoked"}
        try:
            with self._scope(owner,project) as (db,_,generation,_):
                rows=db.execute("""SELECT b.goal_id,g.title,b.generation,b.evidence FROM goal_projects b
                    JOIN goals g ON g.id=b.goal_id
                    WHERE b.owner=? AND b.project=? AND g.stopped=0
                    ORDER BY b.goal_id DESC LIMIT 17""",(owner,project)).fetchall()
                with closing(self.projects.connect(True)) as registry:
                    entry=self.projects._row(registry,owner,project)
                    items=[dict(self._source_view(project,generation,entry,old,evidence,gid),
                                goalId=gid,title=title) for gid,title,old,evidence in rows[:16]]
                return dict(state="reviewed",items=items,truncated=len(rows)>16)
        except PermissionError:
            return {"state":"revoked"}


    def _drop_pair(self, owner):
        ticket=self.pairs.pop(owner,None)
        if ticket:
            ticket["timer"].cancel()
            ticket["observer"].close()

    @contextmanager
    def _pair_scope(self, owner, ids, observer):
        # 登记库与日程库按既有顺序加锁，观察连接跨请求检测切换后又切回。
        with self.projects.lock, closing(self.projects.connect()) as registry, closing(self.connect()) as db:
            registry.execute("BEGIN IMMEDIATE")
            db.execute("BEGIN IMMEDIATE")
            epoch=self.access(db,owner)
            if not epoch:raise PermissionError()
            rows=[]
            for project in ids:
                row=registry.execute("SELECT name,gen FROM projects WHERE owner=? AND id=?",
                                     (owner,project)).fetchone()
                if not row:raise PermissionError()
                rows.append(tuple(row))
            version=observer.execute("PRAGMA data_version").fetchone()[0]
            yield db,(epoch,version,rows)

    def pair_preview(self,owner,ids,details=False,compare=False,weekly=False,today=False):
        with self.lock:
            self._drop_pair(owner)
            if self.closed or len(self.pairs)>=128:raise PermissionError()
            if (type(details) is not bool or type(compare) is not bool or type(weekly) is not bool or type(today) is not bool
                    or ((compare or weekly or today) and not details)
                    or type(ids) is not list or len(ids)!=2 or ids[0]==ids[1]
                    or any(type(k) is not str or not 1<=len(k)<=128 for k in ids)):
                raise ValueError()
            observer=sqlite3.connect(self.projects.path.resolve().as_uri()+"?mode=ro",
                                     uri=True,timeout=2,check_same_thread=False)
            try:
                with self._pair_scope(owner,ids,observer) as (_,stamp):
                    names=[r[0] for r in stamp[2]]
                token=secrets.token_urlsafe(24)
                def expire():
                    with self.lock:
                        if self.pairs.get(owner,{}).get("token")==token:self._drop_pair(owner)
                timer=Timer(60,expire)
                timer.daemon=True
                timer.start()
                self.pairs[owner]=dict(ids=tuple(ids),stamp=stamp,observer=observer,token=token,
                                       timer=timer,end=time.monotonic()+60,details=details,compare=compare,weekly=weekly,today=today)
                return dict(projects=ids,names=names,token=token,seconds=60,details=details,compare=compare,weekly=weekly,today=today)
            except Exception:
                observer.close()
                raise

    @staticmethod
    def _conflicts(db,ticket):
        from datetime import datetime,timezone
        groups={}
        for side,(key,(_,gen)) in enumerate(zip(ticket["ids"],ticket["stamp"][2])):
            rows=db.execute("""SELECT e.id,e.due,b.goal_id FROM goal_projects b
                JOIN goals g ON g.id=b.goal_id AND g.stopped=0
                JOIN goal_steps s ON s.goal_id=g.id
                JOIN entries e ON e.id=s.entry_id AND e.kind='task' AND e.done=0
                WHERE b.owner=? AND b.project=? AND b.generation=? AND e.due IS NOT NULL
                ORDER BY e.id LIMIT 1001""",(ticket["owner"],key,gen))
            for i,(eid,due,gid) in enumerate(rows):
                if i>=1000 or type(due) is not str:raise ValueError()
                dt=datetime.fromisoformat(due)
                if dt.tzinfo is None:raise ValueError()
                minute=dt.astimezone(timezone.utc).replace(second=0,microsecond=0).isoformat()
                groups.setdefault(minute,[[],[]])[side].append((eid,due,gid))
        conflicts=[dict(minute=m,entries=v) for m,v in sorted(groups.items()) if all(v)]
        if ticket["details"]:
            # 只读明确批准的冲突项标题，不读其他任务或项目文档。
            for row in conflicts[:20]:
                row["titles"]=[[db.execute("SELECT content FROM entries WHERE id=?",(e[0],)).fetchone()[0]
                                for e in side[:10]] for side in row["entries"]]
        return dict(writes=0,conflicts=conflicts)

    @staticmethod
    def _alternatives(db, ticket, result, now):
        # 只比较首个已展示的一对一未来冲突；复用原目标改期算法，不生成写入票据。
        for row in result["conflicts"][:20]:
            if all(len(side)==1 for side in row["entries"]):
                entries=[side[0] for side in row["entries"]]
                if all(datetime.fromisoformat(e[1])>now for e in entries):
                    break
        else:
            return dict(status="no_simple_future_conflict", options=[])
        options=[]
        for side,(eid,due,gid) in enumerate(entries):
            other=datetime.fromisoformat(entries[1-side][1])
            try:
                draft=reschedule.preview(db,ticket["owner"],gid,now)
            except ValueError:
                options.append(dict(side=side,id=eid,status="unavailable"))
                continue
            changes=draft["items"]
            moved=next((i for i in changes if i["id"]==eid),None)
            # 不能把尚未移开或截断影响范围的候选称为可行方案。
            if not moved or len(changes)>20:
                options.append(dict(side=side,id=eid,status="unavailable"))
                continue
            after=datetime.fromisoformat(moved["due"])
            duration=reschedule.SESSION_LENGTH
            if after<other+duration and other<after+duration:
                options.append(dict(side=side,id=eid,status="unavailable"))
                continue
            visible=[dict(i,title=str(i["title"])[:160],titleTruncated=len(str(i["title"]))>160) for i in changes]
            options.append(dict(side=side,id=eid,goalId=gid,status="proposal_only",items=visible,
                                unresolved=len(draft["advisories"]),
                                completedPreserved=len(draft["completed_preserved"])))
        return dict(status="proposal_only",minute=row["minute"],options=options)

    @staticmethod
    def _registered_goals(db,ticket,key,gen):
        rows=db.execute("""SELECT g.id,g.title,g.total FROM goal_projects b
            JOIN goals g ON g.id=b.goal_id AND g.stopped=0
            WHERE b.owner=? AND b.project=? AND b.generation=? ORDER BY g.id LIMIT 21""",
            (ticket["owner"],key,gen)).fetchall()
        if len(rows)>20:raise ValueError("project_goal_limit")
        return rows

    @staticmethod
    def _weekly(db,ticket,now):
        # 只统计明确登记的目标；日历周按计划日期分组，无完成时间证据不推断实际完成日期。
        local=now.astimezone(goal_watch.BJ)
        start=local.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=local.weekday())
        next_week=start+timedelta(days=7)
        end=next_week+timedelta(days=7)
        projects=[]
        for key,(_,gen) in zip(ticket["ids"],ticket["stamp"][2]):
            rows=ProjectGoals._registered_goals(db,ticket,key,gen)
            counts=dict(done=0,total=0,thisWeekDue=0,thisWeekDone=0,overdue=0,thisWeekPending=0,
                        nextWeekPending=0,undated=0)
            goals=[];priorities=[];unresolved=[]
            for gid,title,total in rows:
                state,source=goal_watch.snapshot(db,gid,now) if type(total) is int else ("source_changed",None)
                if source is None or state not in ("active","completed"):
                    unresolved.append(gid);continue
                goals.append(dict(id=gid,title=str(title)[:160],done=source["done"],total=source["total"],
                                  sourceIds=source["sourceIds"],sourceDigest=source["sourceDigest"]))
                for k in ("done","total","overdue","undated"):counts[k]+=source[k]
                for eid,content,done,due in db.execute("""SELECT e.id,e.content,e.done,e.due FROM goal_steps s
                    JOIN entries e ON e.id=s.entry_id AND e.kind='task'
                    WHERE s.goal_id=? ORDER BY e.id""",(gid,)):
                    at=datetime.fromisoformat(due).astimezone(goal_watch.BJ) if due else None
                    if at and start<=at<next_week:
                        counts["thisWeekDue"]+=1;counts["thisWeekDone"]+=done
                    if done:continue
                    if at is None:reason="undated"
                    elif at<local:reason="overdue"
                    elif at<next_week:
                        reason="this_week";counts["thisWeekPending"]+=1
                    elif at<end:
                        reason="next_week";counts["nextWeekPending"]+=1
                    else:continue
                    rank=("overdue","this_week","undated","next_week").index(reason)
                    item=dict(goalId=gid,id=eid,title=str(content)[:160],due=due,reason=reason)
                    priorities.append((rank,at or local,eid,item))
            priorities.sort(key=lambda x:x[:3])
            projects.append(dict(counts=counts,goals=goals,unresolved=unresolved,
                                 priorities=[x[3] for x in priorities[:20]],omitted=max(0,len(priorities)-20)))
        return dict(thisWeek=start.date().isoformat(),nextWeek=next_week.date().isoformat(),
                    endExclusive=end.date().isoformat(),projects=projects,
                    basis="scheduled_dates_current_status_only",writes=0)

    @staticmethod
    def _today(db,ticket,result,now):
        # 北京当日计划日期及登记完成状态；不推断实际执行时刻或外部日历。
        local=now.astimezone(goal_watch.BJ)
        start=local.replace(hour=0,minute=0,second=0,microsecond=0)
        end=start+timedelta(days=1)
        projects=[];pending=[]
        for key,(_,gen) in zip(ticket["ids"],ticket["stamp"][2]):
            counts=dict(today=0,done=0,pending=0,overdueToday=0,carryOver=0,undated=0)
            items=[];unresolved=[];today_pending={}
            for gid,title,total in ProjectGoals._registered_goals(db,ticket,key,gen):
                state,source=goal_watch.snapshot(db,gid,now) if type(total) is int else ("source_changed",None)
                if source is None or state not in ("active","completed"):
                    unresolved.append(gid);continue
                for eid,content,done,due in db.execute("""SELECT e.id,e.content,e.done,e.due FROM goal_steps s
                    JOIN entries e ON e.id=s.entry_id AND e.kind='task' WHERE s.goal_id=? ORDER BY e.id""",(gid,)):
                    at=datetime.fromisoformat(due).astimezone(goal_watch.BJ) if due else None
                    item=dict(id=eid,goalId=gid,title=str(content)[:160],titleTruncated=len(str(content))>160,
                              due=due,done=bool(done))
                    if at and start<=at<end:
                        counts["today"]+=1
                        counts["done" if done else "pending"]+=1
                        if not done:
                            counts["overdueToday"]+=int(at<local);today_pending[eid]=item
                        item["category"]="today"
                    elif not done and at and at<start:
                        counts["carryOver"]+=1;item["category"]="carry_over"
                    elif not done and at is None:
                        counts["undated"]+=1;item["category"]="undated"
                    else:continue
                    rank=("today","carry_over","undated").index(item["category"])
                    items.append((rank,at or local,eid,item))
            items.sort(key=lambda x:x[:3])
            projects.append(dict(counts=counts,items=[x[3] for x in items[:20]],
                                 unresolved=unresolved,omitted=max(0,len(items)-20)))
            pending.append(today_pending)
        conflicts=[]
        for row in result["conflicts"]:
            sides=[[pending[i][e[0]] for e in entries if e[0] in pending[i]]
                   for i,entries in enumerate(row["entries"])]
            if all(sides):
                conflicts.append(dict(minute=row["minute"],counts=list(map(len,sides)),
                                      tasks=[side[:10] for side in sides]))
        return dict(date=start.date().isoformat(),timezone="Asia/Shanghai",captured=now.isoformat(),
                    basis="scheduled_dates_current_status_only",projects=projects,
                    conflicts=conflicts[:20],conflictTimesOmitted=max(0,len(conflicts)-20),
                    conflictTimeCount=len(conflicts),writes=0)

    @contextmanager
    def pair_result(self,owner,token,host):
        with self.lock:
            t=self.pairs.get(owner)
            if self.closed or not t or t["token"]!=token:raise PermissionError()
            self.pairs.pop(owner)
            t["timer"].cancel()
        t["owner"]=owner
        now=datetime.now(timezone.utc)
        @contextmanager
        def checked():
            with host.lock,self.lock,self._pair_scope(owner,t["ids"],t["observer"]) as (db,stamp):
                if (self.closed or owner in host.access_pending or stamp!=t["stamp"]
                        or time.monotonic()>=t["end"]):raise PermissionError()
                result=self._conflicts(db,t)
                if t["compare"]:result["alternatives"]=self._alternatives(db,t,result,now)
                if t["weekly"]:result["weekly"]=self._weekly(db,t,now)
                if t["today"]:result["today"]=self._today(db,t,result,now)
                yield result
        with closing(t["observer"]):
            with checked() as result:
                public=dict(writes=0,conflicts=[dict(minute=r['minute'],counts=list(map(len,r['entries'])))
                                                for r in result['conflicts']])
                if t["details"]:
                    # 宿主确认的有限详情，保留超出限制的数量提示。
                    public["detailTimesOmitted"]=max(0,len(result["conflicts"])-20)
                    for output,row in zip(public["conflicts"][:20],result["conflicts"]):
                        output["tasks"]=[[dict(id=e[0],title=str(title)[:160],titleTruncated=len(str(title))>160)
                                          for e,title in zip(side[:10],titles)]
                                         for side,titles in zip(row["entries"],row["titles"])]
            if t["compare"]:public["alternatives"]=result["alternatives"]
            if t["weekly"]:public["weekly"]=result["weekly"]
            if t["today"]:
                public["today"]=result["today"]
                if not (t["weekly"] or t["compare"]):
                    # 仅授权今日简报时，其他日期的冲突明细不随结果返回。
                    public["conflicts"]=result["today"]["conflicts"]
                    public["detailTimesOmitted"]=result["today"]["conflictTimesOmitted"]
            def commit(send_one):
                with checked() as latest:
                    if latest!=result or time.monotonic()>=t["end"]:raise PermissionError()
                    # 复核首字节交付时的本地日期，跨周不能继续展示旧的“本周”。
                    current_day=datetime.now(goal_watch.BJ).date()
                    if t["weekly"] and (current_day-timedelta(days=current_day.weekday())).isoformat()!=result["weekly"]["thisWeek"]:
                        raise PermissionError()
                    if t["today"] and current_day.isoformat()!=result["today"]["date"]:
                        raise PermissionError()
                    if t["compare"]:
                        actual=datetime.now(timezone.utc)
                        for option in result["alternatives"]["options"]:
                            for item in option.get("items",[]):
                                if datetime.fromisoformat(item["due"])<=actual:raise PermissionError()
                    if send_one()!=1:raise OSError("project comparison not delivered")
            yield public,commit
