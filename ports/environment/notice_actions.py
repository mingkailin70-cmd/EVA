"""Same-origin project actions for one bounded, explicitly approved metadata check."""
from contextlib import closing
from threading import RLock
import time

from goal_host import Denied
from ports.environment.file_notice_session import FileNoticeSession


class NoticeActions:
    def __init__(self, jobs):
        self.jobs = jobs
        self.lock = RLock()
        self.entries = {}

    def handle(self, owner, p):
        with self.lock:
            now = time.monotonic()
            for key, (expires, controller) in list(self.entries.items()):
                if now >= expires:
                    controller.close()
                    del self.entries[key]
            action = p["action"]
            fields = set(p) - {"session", "action"}
            c = self.entries.get(owner, (None, None))[1]
            if action == "notice_preview" and fields == {"generation", "fileId", "sha256"}:
                if c is None:
                    if len(self.entries) >= 32:
                        raise Denied()
                    c = FileNoticeSession(self.jobs, owner)
                result = c.bound_preview(p["generation"], p["fileId"], p["sha256"])
                self.entries[owner] = (now + 60, c)
                return result
            if c is None:
                raise Denied()
            if action == "notice_decide" and fields == {"nonce", "confirmed"}:
                if type(p["confirmed"]) is not bool:
                    raise Denied()
                result = c.decide(p["nonce"], confirmed=p["confirmed"])
                if p["confirmed"]:
                    self.entries[owner] = (c.deadline, c)
                else:
                    del self.entries[owner]
                return result, None
            token = p.get("token")
            if action == "notice_revoke" and fields == {"token"}:
                result = c.revoke(token)
                del self.entries[owner]
                return result, None
            if action == "notice_ack" and fields == {"token", "receipt"}:
                result = c.acknowledge(token, p["receipt"])
                c.close()
                del self.entries[owner]
                return result, None
            if action != "notice_check" or fields != {"token"}:
                raise Denied()
            result = c.check(token)
            expected = result.copy()
            def commit(send_one):
                with c.lock:
                    w = c._authorized(token)
                    with w.lock, self.jobs.host.lock, self.jobs.store.lock, closing(self.jobs.db(True)) as db:
                        db.execute("BEGIN IMMEDIATE")
                        if not w._grant(db) or result != expected or time.monotonic() >= c.deadline:
                            raise Denied()
                        if result["state"] == "unread":
                            item = w.inbox_item()
                            if not item or dict(state="unread", **item) != expected:
                                raise Denied()
                        if send_one() != 1:
                            raise OSError("notice result unavailable")
            return result, commit
