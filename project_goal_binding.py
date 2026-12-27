"""仅供隔离宿主使用。项目归属只在创建目标时另行确认，不推断历史记录。"""
from contextlib import closing, contextmanager
from threading import Lock, Timer
import secrets
import sqlite3
import time

import goals_local


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS goal_projects(
        goal_id INTEGER PRIMARY KEY REFERENCES goals(id) ON DELETE CASCADE,
        owner TEXT NOT NULL, project TEXT NOT NULL, generation TEXT NOT NULL)""")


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

    def preview(self, owner, project, spec, now):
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
                    result=goals_local.change(db, dict(spec, session=owner), now)
                    token=result.pop("token")
                    nonce=secrets.token_urlsafe(24)
                timer = Timer(self.ttl, self._expire, (owner, nonce))
                timer.daemon = True
                timer.start()
                self.pending[owner]=(time.monotonic()+self.ttl,nonce,project,generation,epoch,token,observer,version,timer)
                return dict(result,project=project,projectName=name,nonce=nonce)
            except Exception:
                if token is not None:
                    goals_local.change(None,dict(action="cancel_goal",session=owner,token=token),now)
                if observer is not None:observer.close()
                raise

    def decide(self, owner, nonce, *, confirm, now):
        # 浏览器不能补填归属、原始目标票据或内容。
        with self.lock:
            if self.closed:raise PermissionError()
            pending = self.pending.get(owner)
            if not pending or pending[1] != nonce or type(confirm) is not bool:
                raise PermissionError()
            del self.pending[owner]
        end, _, project, generation, epoch, token, observer, version, timer = pending
        timer.cancel()
        if not confirm:
            return self._retire(owner,pending)
        try:
            with self._scope(owner, project) as (db, _, actual, grant):
                if (actual != generation or grant != epoch or time.monotonic() >= end
                        or observer.execute("PRAGMA data_version").fetchone()[0]!=version):
                    raise PermissionError()
                result = goals_local.change(db, dict(action="confirm", session=owner, token=token), now)
                db.execute("INSERT INTO goal_projects VALUES(?,?,?,?)",
                           (result["id"], owner, project, generation))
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

    def pair_preview(self,owner,ids,details=False):
        with self.lock:
            self._drop_pair(owner)
            if self.closed or len(self.pairs)>=128:raise PermissionError()
            if (type(details) is not bool or type(ids) is not list or len(ids)!=2 or ids[0]==ids[1]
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
                                       timer=timer,end=time.monotonic()+60,details=details)
                return dict(projects=ids,names=names,token=token,seconds=60,details=details)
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

    @contextmanager
    def pair_result(self,owner,token,host):
        with self.lock:
            t=self.pairs.get(owner)
            if self.closed or not t or t["token"]!=token:raise PermissionError()
            self.pairs.pop(owner)
            t["timer"].cancel()
        t["owner"]=owner
        @contextmanager
        def checked():
            with host.lock,self.lock,self._pair_scope(owner,t["ids"],t["observer"]) as (db,stamp):
                if (self.closed or owner in host.access_pending or stamp!=t["stamp"]
                        or time.monotonic()>=t["end"]):raise PermissionError()
                yield self._conflicts(db,t)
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
            def commit(send_one):
                with checked() as latest:
                    if latest!=result or time.monotonic()>=t["end"]:raise PermissionError()
                    if send_one()!=1:raise OSError("project comparison not delivered")
            yield public,commit
