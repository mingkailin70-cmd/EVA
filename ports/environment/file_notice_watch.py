"""Explicit host file observation to an atomic, local notice claim (no delivery)."""
from contextlib import closing
from datetime import datetime, timezone
from threading import RLock

from goal_host import Denied
from local_projects import h
from ports.environment.file_metadata_observation import FileMetadataObservation
from ports.environment.file_refresh_observation import FileRefreshObservation
from ports.event_notice import pending_file_notices, pending_metadata_notices


def initialize(db):
    """Additive schema for the existing host database, not a second scheduler."""
    db.execute("""CREATE TABLE IF NOT EXISTS file_notice_claims(
        owner TEXT NOT NULL, receipt_key TEXT NOT NULL,
        claimed_at TEXT NOT NULL, PRIMARY KEY(owner,receipt_key))""")


class FileNoticeWatch:
    """Host constructs after explicit opt-in; never accept serialized observations.

    current and subscribed are host callbacks, not model/UI assertions. They must
    be side-effect-free and guarded by the host lock for changes to subscription.
    The host must mint a unique watch_id per enrollment, never reuse it for a distinct watch.
    The host may retain this in-memory watch during quiet time; restart loses
    unclaimed evidence, but persisted claims cannot be replayed.
    """
    def _scope(self, jobs, binding, current, subscribed, enabled, mode):
        if mode not in ("metadata", "refresh") or not all(
                callable(x) for x in (current, subscribed, enabled)):
            raise ValueError("invalid_file_notice_scope")
        self.jobs, self.binding = jobs, tuple(binding)
        self.current, self.subscribed, self.enabled = current, subscribed, enabled
        self.mode, self.event, self.lock = mode, None, RLock()
        self.captured, self.observer = False, None
        self.closed = False

    def __init__(self, jobs, binding, current, subscribed, enabled, *, mode):
        self._scope(jobs, binding, current, subscribed, enabled, mode)
        owner, session, task, project, gen, fid, sha, wid = self.binding
        with jobs.host.lock, jobs.store.lock, closing(jobs.db(True)) as db:
            self.epoch = jobs.epoch(db, owner)
            if not self._grant(db) or not jobs.store.current(owner, project, gen):
                raise Denied()
            # 只允许现有可信宿主观测器生成证据，不能提交任意字典。
            if mode == "metadata":
                self.observer = FileMetadataObservation(jobs.store, *self.binding, self.current)
            else:
                self.observer = FileRefreshObservation(
                    jobs, owner, session, task, project, fid, sha, gen, wid,
                    lambda *_: self.current(*self.binding))

    def _grant(self, db):
        owner, _, _, project, *_ = self.binding
        try:
            return (not self.closed and self.epoch is not None and owner not in self.jobs.host.access_pending
                    and self.jobs.epoch(db, owner) == self.epoch
                    and self.jobs.store.selected(owner) == project
                    and self.current(*self.binding) is True and not self.closed)
        except Exception:
            return False

    def capture(self):
        """One-shot capture under the existing host/registry fences."""
        def accept(event):
            self.event = dict(event)
            return 1
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if self.captured:
                raise Denied()
            self.captured = True
            with closing(self.jobs.db(True)) as db:
                if not self._grant(db):
                    raise Denied()
            try:
                self.observer.observe(accept)
            except BaseException:
                self.event = None
                raise

    def _source(self, db, wid, base, target=None):
        owner, _, _, project, gen, fid, sha, watch_id = self.binding
        if not self._grant(db) or (wid, base) != (watch_id, gen):
            return False
        if self.mode == "metadata":
            return self.jobs.store.current(owner, project, gen)
        _, status = self.jobs._snapshot(owner, project, db)
        receipt = status.get("sourceChanges") or {}
        if (status.get("resultCurrent") is not True
                or receipt.get("baseGeneration") != gen
                or receipt.get("targetGeneration") != target):
            return False
        # 重新核对当前刷新回执，拒绝过期、替换或伪造观测。
        expected = {"modified": "content_changed", "removed": "source_changed",
                    "replaced": "source_changed"}
        matches = [r for r in receipt["files"] if h(project + "\0" + r["file"])[:24] == fid]
        return (len(matches) == 1 and matches[0]["oldSha256"] == sha
                and expected.get(matches[0]["state"]) == self.event["status"])

    def claim(self, now=None):
        """Atomically claim one ready notice; none during quiet time/revocation.
        No external delivery; the caller must not treat this as delivered.
        """
        now = now or datetime.now(timezone.utc)
        owner = self.binding[0]
        with self.lock, self.jobs.host.lock, self.jobs.store.lock, closing(self.jobs.db(True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self.event is None or not self._grant(db):
                return None
            factory = pending_metadata_notices if self.mode == "metadata" else pending_file_notices
            if self.enabled() is not True:
                return None
            notices = factory([self.event], now=now,
                authorized=lambda *args: self._source(db, *args),
                subscribed=lambda wid, status: self.subscribed(self.binding, status),
                enabled=True)
            if not notices or not notices[0]["ready"]:
                return None
            notice = notices[0]
            # 订阅或设置变化后重新核对授权、版本，再原子登记。
            if (self.enabled() is not True
                    or self.subscribed(self.binding, notice["status"]) is not True
                    or not self._source(db, self.event["watch_id"], self.event["source_revision"],
                                        self.event.get("target_revision"))):
                return None
            inserted = db.execute("""INSERT OR IGNORE INTO file_notice_claims
                (owner,receipt_key,claimed_at) VALUES(?,?,?)""",
                (owner,notice["receipt_key"],now.isoformat())).rowcount
            return notice if inserted == 1 else None

    def close(self):
        with self.lock:
            self.closed = True
            self.event = None
            if self.mode == "metadata" and self.observer is not None:
                self.observer.close()
