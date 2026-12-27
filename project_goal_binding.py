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
