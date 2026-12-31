"""Bounded Windows process evidence through the same host notice outbox."""
from contextlib import closing
from hashlib import sha256
import json
import secrets
from threading import RLock

from goal_host import Denied
from ports.environment.file_notice_outbox import NoticeOutbox, initialize
from ports.environment.process_notice import ProcessNotice


class ProcessNoticeOutbox(NoticeOutbox):
    """Host-only. A unique watch ID is issued for each explicit enrollment.

    jobs supplies the same DB/ACL/fences already used for file notices. The
    authorized, subscribed and enabled callbacks must be live host predicates
    under the host fence. There is intentionally no restore: a process grant
    and its pinned identity are in-memory and expire after at most 60 seconds.
    A late/quiet row is retained as audit metadata, not actionable authority.
    """

    def __init__(self, jobs, owner, session, task, authorized, subscribed, enabled, *,
                 watch_id, source_revision, pid, started, seconds=60):
        if not callable(enabled):
            raise ValueError("invalid_process_notice_scope")
        self.jobs, self.enabled = jobs, enabled
        self.binding = (owner, session, task, watch_id, source_revision, pid, started)
        self.mode, self.lock = "process", RLock()
        self._live_nonce = secrets.token_hex(16)
        self.process = None
        with jobs.host.lock, jobs.store.lock, closing(jobs.db(True)) as db:
            self.epoch = jobs.epoch(db, owner)
            if not self._grant(db) or self._row(db) is not None:
                raise Denied()
            self.process = ProcessNotice(
                owner, session, task, authorized, subscribed,
                watch_id=watch_id, source_revision=source_revision, pid=pid,
                started=started, seconds=seconds)

    def _grant(self, db):
        owner = self.binding[0]
        try:
            valid = (self.epoch is not None and owner not in self.jobs.host.access_pending
                     and self.jobs.epoch(db, owner) == self.epoch)
        except Exception:
            valid = False
        if not valid:
            self.close()
        return valid

    def _candidate(self, db, now):
        if self.process is None or not self._grant(db):
            return None
        try:
            items = self.process.pending(now=now, enabled=self.enabled() is True)
            if not items or self.enabled() is not True or not self._grant(db):
                return None
            return items[0]
        except Exception:
            self.close()
            return None

    def _target_revision(self, notice):
        # 仅保存活体观察的摘要，不存PID、创建时间或能恢复授权的证据。
        proof = [self._live_nonce, notice["status"], notice["observed_at"],
                 notice.get("exit_code")]
        return sha256(json.dumps(proof, separators=(",", ":")).encode()).hexdigest()

    def _load(self, db, row, now):
        n = self._candidate(db, now)
        if (row is None or row["acl_epoch"] != self.epoch
                or n is None or n["receipt_key"] != row["receipt_key"]
                or n["status"] != row["status"] or n["observed_at"] != row["observed_at"]
                or self._target_revision(n) != row["target_revision"]):
            return None
        return n

    def capture(self, now=None):
        """Poll the pinned process; running yields nothing, final evidence can queue."""
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            with closing(self.jobs.db(True)) as db:
                if self.process is None or not self._grant(db):
                    raise Denied()
            try:
                self.process.poll(enabled=self.enabled() is True)
            except PermissionError:
                self.close()
                raise
            return self.queue(now)

    def close(self):
        with self.lock:
            if self.process is not None:
                self.process.close()
                self.process = None
