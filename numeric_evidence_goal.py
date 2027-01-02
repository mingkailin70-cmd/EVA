"""Use only a delivered, authorized numeric comparison to review a linked goal."""
from copy import deepcopy
from secrets import token_urlsafe
from threading import RLock

from project_goal_binding import ProjectGoals
from goal_host import Denied
from project_goal_sources import bind_comparison


class NumericEvidenceGoalStage:
    """Trusted host bridge, never constructed from a model or client fact payload."""

    def __init__(self, offer, result, goals):
        p = offer.project
        if (type(goals) is not ProjectGoals or p.store is not goals.projects
                or offer.alignment not in ("explicit_text_key", "explicit_key_sum")
                or result.get("state") != "literal_comparison"
                or result.get("alignment") != offer.alignment
                or result.get("leftSelection") != offer.left
                or result.get("rightSelection") != offer.right
                or result.get("generation") != p.generation
                or result.get("metric") != offer.metric or result.get("unit") != offer.unit
                or result.get("unitVerified") is not False or not p.files.pin):
            raise Denied()
        self.offer, self.project, self.goals = offer, p, goals
        self.lock = RLock()
        self.offer_id = token_urlsafe(24)
        self.state, self.ticket, self.nonce = "new", None, None
        # 可信比较回执只固定数据及来源，客户端仅选择已显示的序号。
        self._pairs = deepcopy(result["pairs"])
        _, gen, catalog = p.store.source_catalog(offer.owner)
        if gen != p.generation:
            raise Denied()
        self._sources = []
        for sel in (offer.left, offer.right):
            matches = [f for f in catalog["files"] if (f["fileId"], f["sha256"]) == sel[:2]]
            if len(matches) != 1:
                raise Denied()
            self._sources.append(dict(file=matches[0]["file"], fileId=sel[0],
                                      sha256=sel[1], sheet=sel[2], keyColumn=sel[3],
                                      valueColumn=sel[4], firstRow=sel[5], lastRow=sel[6]))
        self._guard()

    def _guard(self):
        o, p = self.offer, self.project
        # 原项目租期持有NTFS源句柄；不重新授权、不重新打开来源。
        if (self.state not in ("new", "preview") or p.closed
                or o.current(o.owner, o.epoch) is not True
                or p.knowledge_version() != o.version or not p.files.pin):
            raise Denied()
        p.guard(p.ticket)

    def choices(self, owner):
        with self.lock, self.project.lock:
            if owner != self.offer.owner or self.state != "new":
                raise Denied()
            self._guard()
            return [dict(index=i, **deepcopy(row)) for i, row in enumerate(self._pairs, 1)
                    if row["state"] != "equal"]

    def preview(self, owner, indices, spec, now):
        with self.lock, self.project.lock:
            if (owner != self.offer.owner or self.state != "new"
                    or type(indices) is not list or not 1 <= len(indices) <= 3
                    or any(type(i) is not int or not 1 <= i <= len(self._pairs) for i in indices)
                    or len(set(indices)) != len(indices)
                    or any(self._pairs[i-1]["state"] == "equal" for i in indices)
                    or type(spec) is not dict or spec.get("action") != "preview" or "session" in spec):
                raise Denied()
            try:
                self._guard()
                self._selected = [dict(index=i, **deepcopy(self._pairs[i-1])) for i in indices]
                view = self.goals.preview(owner, self.project.key, deepcopy(spec), now,
                    evidence=bind_comparison(self.project, self._evidence()))
                self.ticket = view.pop("nonce")
                self.task_count = len(view["items"])
                self._guard()
                self.nonce = token_urlsafe(24)
                self.state = "preview"
                return dict(view, nonce=self.nonce, writes=0, comparison=self._evidence(),
                            sourceNote="Literal selected comparison; schedule is a separate reviewed proposal.")
            except BaseException:
                self.cancel()
                raise

    def _evidence(self):
        o = self.offer
        return dict(alignment=o.alignment, metric=o.metric, unit=o.unit, unitVerified=False,
                    generation=self.project.generation, sources=deepcopy(self._sources),
                    pairs=deepcopy(self._selected))

    def confirm(self, owner, nonce, *, confirmed, now):
        with self.lock, self.project.lock:
            if (self.state != "preview" or owner != self.offer.owner or nonce != self.nonce
                    or type(confirmed) is not bool):
                raise Denied()
            if not confirmed:
                return self.cancel()
            try:
                self._guard()
                # 原事务在写前和写后核查来源；最后一项失败则全表回滚。
                result = self.goals.decide(owner, self.ticket, confirm=True, now=now,
                                           commit_guard=self._guard)
                self.ticket = None
                self.state = "completed"
                return dict(result, writes=1, tasksCreated=self.task_count,
                            comparison=self._evidence())
            finally:
                self.cancel()
                self.project.close()

    def cancel(self):
        with self.lock:
            if self.state in ("new", "preview"):
                self.state = "cancelled"
                try:
                    if self.ticket:
                        try:
                            self.goals.decide(self.offer.owner, self.ticket, confirm=False, now=None)
                        except PermissionError:
                            pass
                finally:
                    self.ticket = None
                    self.project.close()
            return dict(state=self.state, writes=0)
