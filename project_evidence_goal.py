"""Host-only bridge from a delivered, selected project excerpt to a reviewed goal.

The schedule/title is supplied by the user or separately reviewed proposal. It
is not inferred as a factual requirement from the evidence. No model tool may
execute confirmation or receive a token.
"""
from threading import RLock
import secrets
from copy import deepcopy

from kb_excerpt_copy import ExcerptCopy
from project_goal_binding import ProjectGoals
from goal_host import Denied
from project_goal_sources import bind_citations,citation_location


class EvidenceGoalStage:
    def __init__(self, offer, goals, owner, refs, current):
        if (type(offer) is not ExcerptCopy or type(goals) is not ProjectGoals
                or not callable(current) or type(refs) is not list or not 1 <= len(refs) <= 3
                or any(type(r) is not str for r in refs) or len(set(refs)) != len(refs)):
            raise Denied()
        self.offer, self.goals, self.owner, self.refs, self.current = offer, goals, owner, tuple(refs), current
        self.lock = RLock()
        self.state, self.ticket, self.nonce = "new", None, None
        with offer.lock:
            if (offer.state != "read" or offer.owner != owner or offer.project.store is not goals.projects
                    or offer.second or offer.method != "lexical_and"):
                raise Denied()
            self.project = offer.project.key
            # Reserve this exact result for one purpose; original read/export token cannot be reused.
            self._guard("read")
            offer.state = "goal_preview"

    def _guard(self, expected="goal_preview"):
        o = self.offer
        if o.state != expected or self.current() is not True:
            raise Denied()
        with o.host.lock:
            o.check()
            rows = {r["ref"]:r for r in o.reviewed_items(o.query, o.items)}
            restricted = getattr(o, "allowed_refs", None)
            if (not set(self.refs) <= rows.keys()
                    or restricted is not None and not set(self.refs) <= restricted):
                raise Denied()
            return [dict(ref=r, file=rows[r]["file"], fileId=rows[r]["file_id"],
                         sha256=rows[r]["content_sha256"], quote=rows[r]["quote"],
                         location=citation_location(rows[r]))
                    for r in self.refs]

    def preview(self, spec, now):
        with self.lock, self.offer.lock, self.offer.host.lock:
            if self.state != "new":
                raise Denied()
            try:
                sources = self._guard()
                result = self.goals.preview(self.owner, self.project, deepcopy(spec), now,
                                            evidence=bind_citations(self.offer.project,sources))
                self.task_count = len(result["items"])
                self.ticket = result.pop("nonce")
                self._guard()
                self.nonce = secrets.token_urlsafe(24)
                self.state = "preview"
                return dict(result, nonce=self.nonce, writes=0, sources=deepcopy(sources),
                            sourceNote="selected project evidence; schedule is a separate reviewed proposal")
            except BaseException:
                self.cancel()
                raise

    def confirm(self, owner, nonce, *, confirmed, now):
        with self.lock, self.offer.lock, self.offer.host.lock:
            if self.state != "preview" or owner != self.owner or nonce != self.nonce or type(confirmed) is not bool:
                raise Denied()
            if not confirmed:
                return self.cancel()
            try:
                self._guard()
                result = self.goals.decide(self.owner, self.ticket, confirm=True, now=now, commit_guard=self._guard)
                self.ticket = None
                self.state = "completed"
                return dict(result, writes=1, tasksCreated=self.task_count, sourceRefs=list(self.refs))
            finally:
                self.cancel()
                self.offer.cancel()

    def cancel(self):
        with self.lock:
            if self.state in ("new","preview"):
                self.state = "cancelled"
                try:
                    if self.ticket:
                        try:
                            self.goals.decide(self.owner, self.ticket, confirm=False, now=None)
                        except PermissionError:
                            pass  # underlying ticket already retired
                finally:
                    self.ticket = None
                    self.offer.cancel()
            return dict(state=self.state,writes=0)