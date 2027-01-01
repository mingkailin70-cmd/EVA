"""Host-only one-shot process enrollment; no scheduler or new receipt database."""
from contextlib import closing
import re
import secrets
from threading import RLock, Timer
import time

from goal_host import Denied
from ports.environment.file_notice_outbox import FileNoticeOutbox
from ports.environment.process_notice_outbox import ProcessNoticeOutbox


class _LocalProcessInbox(ProcessNoticeOutbox):
    # 复用现有可信本地收件箱，不建立另一套通知或回执机制。
    _inbox_key = FileNoticeOutbox._inbox_key
    _inbox_row = FileNoticeOutbox._inbox_row
    deliver_inbox = FileNoticeOutbox.deliver_inbox
    inbox_item = FileNoticeOutbox.inbox_item


class ProcessNoticeSession:
    """Only a trusted host can resolve registered identities or submit decisions.

    registered(owner, session, task, registration_id) returns (pid, started,
    source_revision), or None if no longer authorized. The host must resolve
    this exclusively from its live task registry under its existing fence.
    Client supplied PIDs, process names, events and callback URLs are forbidden.
    """

    def __init__(self, jobs, owner, session, task, registered):
        if not callable(registered) or not all(
                type(s) is str and 1 <= len(s) <= 96 for s in (owner, session, task)):
            raise Denied()
        self.jobs, self.owner, self.session, self.task = jobs, owner, session, task
        self.registered = registered
        self.lock = RLock()
        self.pending = self.active = self.watch = self.timer = None

    def _identity(self, registration_id):
        try:
            value = self.registered(self.owner, self.session, self.task, registration_id)
            pid, started, revision = value
        except Exception:
            raise Denied() from None
        if (type(pid) is not int or not 0 < pid <= 0xffffffff
                or type(started) is not int or started <= 504911232000000000
                or type(revision) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", revision)):
            raise Denied()
        return pid, started, revision

    def _epoch(self):
        with closing(self.jobs.db(True)) as db:
            epoch = self.jobs.epoch(db, self.owner)
        if epoch is None or self.owner in self.jobs.host.access_pending:
            raise Denied()
        return epoch

    def preview(self, registration_id):
        if type(registration_id) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", registration_id):
            raise Denied()
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if self.active is not None:
                raise Denied()
            self.pending = None
            scope = self._identity(registration_id)
            epoch = self._epoch()
            nonce = secrets.token_hex(24)
            self.pending = (nonce, time.monotonic()+60, registration_id, scope, epoch)
            return dict(state="preview", nonce=nonce, registration_id=registration_id,
                        pid=scope[0], started=scope[1], mode="process", seconds=60)

    def decide(self, nonce, *, confirmed):
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if type(nonce) is not str or not self.pending or self.pending[0] != nonce:
                raise Denied()
            _, until, registration_id, scope, epoch = self.pending
            self.pending = None
            if confirmed is not True:
                return dict(state="dismissed")
            if time.monotonic() >= until or self._epoch() != epoch or self._identity(registration_id) != scope:
                raise Denied()
            pid, started, revision = scope
            token = secrets.token_hex(24)
            expected = (self.owner, self.session, self.task, token, revision, pid, started)
            self.active = (token, registration_id, scope, epoch)
            def current(*binding):
                try:
                    return (self.active is not None and self.active[0] == token
                            and binding == expected and self._identity(registration_id) == scope
                            and self.owner not in self.jobs.host.access_pending)
                except Denied:
                    return False
            try:
                self.watch = _LocalProcessInbox(self.jobs, *expected[:3], current,
                    lambda *binding: current(*binding[:-1]), lambda: self.active is not None,
                    watch_id=token, source_revision=revision, pid=pid, started=started)
                if self.watch.epoch != epoch:
                    raise Denied()
                # 确认后立即固定原进程句柄，不在后续轮询时重新查找 PID。
                self.watch.capture()
                self.timer = Timer(max(0, self.watch.process._observation.until-time.monotonic()),
                                   self._expire, args=(token,))
                self.timer.daemon = True
                self.timer.start()
            except BaseException:
                self.close()
                raise
            return dict(state="enrolled", token=token)

    def _expire(self, token):
        with self.lock:
            if self.active is not None and self.active[0] == token:
                self.close()

    def _authorized(self, token):
        if type(token) is not str or not self.active or token != self.active[0] or not self.watch:
            raise Denied()
        _, registration_id, scope, epoch = self.active
        try:
            if (self._epoch() != epoch or self._identity(registration_id) != scope
                    or self.watch.process is None
                    or time.monotonic() >= self.watch.process._observation.until):
                raise Denied()
        except Denied:
            self.close()
            raise
        return self.watch

    def check(self, token):
        # 仅由既有 host tick 调用；自身不创建重复轮询任务。
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            watch = self._authorized(token)
            try:
                watch.capture()
                status = watch.status()
                if not status:
                    return dict(state="no_notice")
                if status["state"] != "confirmed":
                    status = watch.deliver_inbox()
                if status and status["state"] == "confirmed":
                    item = watch.inbox_item()
                    return dict(state="unread", **item) if item else dict(state="no_notice")
                return dict(state=status["state"]) if status else dict(state="no_notice")
            except (PermissionError, Denied):
                self.close()
                raise

    def acknowledge(self, token, receipt):
        if type(receipt) is not str or not receipt:
            raise Denied()
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            result = self._authorized(token).inbox_item(acknowledge=receipt)
            if not result:
                raise Denied()
            self.close()
            return result

    def revoke(self, token):
        with self.lock:
            if type(token) is not str or not self.active or token != self.active[0]:
                raise Denied()
            self.close()
            return dict(state="revoked")

    def close(self):
        with self.lock:
            self.pending = self.active = None
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            if self.watch is not None:
                self.watch.close()
                self.watch = None
