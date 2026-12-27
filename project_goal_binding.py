"""仅供隔离宿主使用。项目归属只在创建目标时另行确认，不推断历史记录。"""
from contextlib import closing, contextmanager
from threading import Lock
import secrets
import time

import goals_local


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS goal_projects(
        goal_id INTEGER PRIMARY KEY REFERENCES goals(id) ON DELETE CASCADE,
        owner TEXT NOT NULL, project TEXT NOT NULL, generation TEXT NOT NULL)""")


class ProjectGoals:
    def __init__(self, projects, connect, access):
        self.projects, self.connect, self.access = projects, connect, access
        self.pending = {}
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

    def preview(self, owner, project, spec, now):
        if spec.get("action") != "preview" or "session" in spec:
            raise ValueError()
        with self._scope(owner, project) as (db, name, generation, epoch):
            result = goals_local.change(db, dict(spec, session=owner), now)
            nonce = secrets.token_urlsafe(24)
            with self.lock:
                self.pending = {k:v for k,v in self.pending.items()
                                if v[0] > time.monotonic() and k != owner}
                self.pending[owner] = (time.monotonic()+300, nonce, project, generation,
                                       epoch, result.pop("token"))
            return dict(result, project=project, projectName=name, nonce=nonce)

    def decide(self, owner, nonce, *, confirm, now):
        # 浏览器不能补填归属、原始目标票据或内容。
        with self.lock:
            pending = self.pending.get(owner)
            if not pending or pending[1] != nonce or type(confirm) is not bool:
                raise PermissionError()
            del self.pending[owner]
        end, _, project, generation, epoch, token = pending
        if not confirm:
            return goals_local.change(None, dict(action="cancel_goal", session=owner, token=token), now)
        try:
            with self._scope(owner, project) as (db, _, actual, grant):
                if actual != generation or grant != epoch or time.monotonic() >= end:
                    raise PermissionError()
                result = goals_local.change(db, dict(action="confirm", session=owner, token=token), now)
                db.execute("INSERT INTO goal_projects VALUES(?,?,?,?)",
                           (result["id"], owner, project, generation))
                return result
        finally:
            # 版本变化或锁争用也销毁未使用的底层预览。
            goals_local.change(None, dict(action="cancel_goal", session=owner, token=token), now)

    def linked(self, owner, project):
        # 只返回已获授权且版本仍一致的关联。历史目标仍属于个人日程。
        with self._scope(owner, project) as (db, _, generation, _):
            return [r[0] for r in db.execute("""SELECT b.goal_id FROM goal_projects b
                JOIN goals g ON g.id=b.goal_id WHERE g.stopped=0 AND b.owner=?
                AND b.project=? AND b.generation=? ORDER BY b.goal_id""",
                (owner, project, generation))]
