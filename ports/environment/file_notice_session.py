"""Trusted controller for one explicitly approved metadata or refresh observation."""
from contextlib import closing
from datetime import datetime, timezone
from threading import RLock, Timer
import secrets
import time

from goal_host import Denied
from index_jobs import ACTIVE
from ports.environment.changed_source_review import ChangedSourceReview


class FileNoticeSession:
    """One local workspace session. Never accept paths, callbacks or events from a client."""

    def __init__(self, jobs, owner, *, clock=time.monotonic):
        self.jobs, self.owner, self.clock = jobs, owner, clock
        self.lock = RLock()
        self._frame = self.pending = self.active = self.watch = self.timer = None
        self.mode = self.deadline = self.refresh_job = self.review = self.review_receipt = None

    def _scope(self, generation, file_id, digest):
        jobs, owner = self.jobs, self.owner
        with closing(jobs.db(True)) as db:
            version = jobs.epoch(db, owner)
        if version is None or owner in jobs.host.access_pending:
            raise Denied()
        project, gen, catalog = jobs.store.source_catalog(owner)
        if generation != gen or not any((f["fileId"], f["sha256"]) == (file_id, digest)
                                         for f in catalog["files"]):
            raise Denied()
        return (project, generation, file_id, digest, version)

    def preview(self, generation, file_id, digest, *, mode="metadata"):
        if mode not in ("metadata","refresh") or any(
                type(s) is not str or not 0 < len(s) <= 128 for s in (generation, file_id, digest)):
            raise Denied()
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if self.active is not None:
                raise Denied()
            self._frame = self.pending = None
            scope = self._scope(generation, file_id, digest)
            nonce = secrets.token_hex(24)
            self.pending = (nonce, self.clock()+60, scope, mode)
            return dict(state="preview", nonce=nonce, generation=generation,
                        fileId=file_id, sha256=digest, mode=mode, seconds=60)

    def bound_preview(self, generation, file_id, digest, *, mode="metadata"):
        """Hold the decision until the trusted HTTP writer submits its first byte."""
        with self.lock:
            body = self.preview(generation, file_id, digest, mode=mode)
            pending, self.pending = self.pending, None
            expected = body.copy()
            # A newer preview or close invalidates even an unsent frame.
            marker = self._frame = object()

        def commit(send_one):
            with self.lock:
                if self._frame is not marker:
                    raise Denied()
                self._frame = None
                with self.jobs.host.lock, self.jobs.store.lock, closing(self.jobs.db(True)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    if (body != expected or self.active is not None
                            or self._scope(generation, file_id, digest) != pending[2]
                            or self.clock() >= pending[1]):
                        raise Denied()
                    if send_one() != 1:
                        raise OSError("notice preview first byte unavailable")
                    self.pending = pending
        return body, commit

    def decide(self, nonce, *, confirmed):
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            if type(nonce) is not str or not self.pending or self.pending[0] != nonce:
                raise Denied()
            _, until, scope, mode = self.pending
            self.pending = None
            if confirmed is not True:
                return dict(state="dismissed")
            if self.clock() >= until or self._scope(*scope[1:4]) != scope:
                raise Denied()
            token = secrets.token_hex(24)
            expected = (self.owner, self.owner, token, *scope[:4])
            def live():
                return self.active == token and (mode == "metadata" or self.clock() < self.deadline)
            def current(*binding):
                return live() and binding[:-1] == expected
            def approve(requested, binding):
                return requested == mode and self.clock() < until and current(*binding)
            self.active, self.mode, self.deadline = token, mode, self.clock()+60
            try:
                self.watch = self.jobs.enroll_file_notice(
                    *expected, mode=mode, approved=approve, current=current,
                    subscribed=lambda binding, status: current(*binding),
                    enabled=live)
                if self.watch.epoch != scope[-1]:
                    raise Denied()
                # Refresh review may never outlive the original observation grant.
                self.timer = Timer(max(0,self.deadline-self.clock()), self._expire, args=(token,))
                self.timer.daemon = True
                self.timer.start()
            except BaseException:
                self.close()
                raise
            return dict(state="enrolled", token=token)

    def _expire(self, token):
        with self.lock:
            if self.active == token and self.watch and (self.mode == "refresh" or not self.watch.captured):
                self.close()

    def _authorized(self, token):
        if type(token) is not str or token != self.active or not self.watch:
            raise Denied()
        w = self.watch
        if self.mode == "refresh":
            with w.lock, self.jobs.host.lock, self.jobs.store.lock, closing(self.jobs.db(True)) as db:
                if (self.clock() >= self.deadline or w.observer is None
                        or time.monotonic() >= w.observer.until or not w._grant(db)):
                    self.close()
                    raise Denied()
        return w

    def bind_refresh(self, token, job_id):
        """Trusted host only: attach the already explicitly accepted IndexJobs job.

        The existing refresh controller owns scheduling and execution. Observing a
        refresh does not itself authorize reading or starting a new index job.
        """
        with self.lock:
            w = self._authorized(token)
            with w.lock,self.jobs.host.lock,self.jobs.store.lock,closing(self.jobs.db(True)) as db:
                if self.mode != "refresh" or self.refresh_job is not None or type(job_id) is not str:
                    raise Denied()
                row = self.jobs.row(db,self.owner,w.binding[3])
                if (row is None or row["job"]!=job_id or row["base_gen"]!=w.binding[4]
                        or row["acl_epoch"]!=w.epoch or row["state"] not in (*ACTIVE,"completed")):
                    raise Denied()
                self.refresh_job = (job_id,row["target_gen"])
                return dict(state="awaiting_refresh",job=job_id)

    def _ready_refresh(self, w):
        if self.refresh_job is None:
            return False
        jobs = self.jobs
        with jobs.host.lock,jobs.store.lock,closing(jobs.db(True)) as db:
            row = jobs.row(db,self.owner,w.binding[3])
            if (row is None or (row["job"],row["target_gen"])!=self.refresh_job
                    or row["base_gen"]!=w.binding[4] or row["acl_epoch"]!=w.epoch):
                raise Denied()
            if row["state"] in ACTIVE:
                return False
            _, status = jobs._snapshot(self.owner,w.binding[3],db)
            receipt = status.get("sourceChanges") or {}
            if (row["state"]!="completed" or status.get("resultCurrent") is not True
                    or receipt.get("baseGeneration")!=w.binding[4]
                    or receipt.get("targetGeneration")!=self.refresh_job[1]):
                raise Denied()
            return True

    def check(self, token):
        with self.lock:
            watch = self._authorized(token)
            try:
                if self.mode == "refresh":
                    # 等真实索引完成回执；运行中的查询不消耗一次性观察。
                    with watch.lock,self.jobs.host.lock,self.jobs.store.lock:
                        if not self._ready_refresh(watch):
                            return dict(state="awaiting_refresh")
                        return watch.check_inbox() or dict(state="no_notice")
                return watch.check_inbox() or dict(state="no_notice")
            except (PermissionError, Denied):
                self.close()
                raise
            finally:
                if watch.mode == "metadata" and watch.captured and watch.observer is not None:
                    watch.observer.close()

    def acknowledge(self, token, receipt):
        if type(receipt) is not str or not receipt:
            raise Denied()
        with self.lock:
            result = self._authorized(token).inbox_item(acknowledge=receipt)
            if not result:
                raise Denied()
            return result

    def _confirmed_receipt(self, w, receipt):
        if self.mode!="refresh" or type(receipt) is not str or not self._ready_refresh(w):
            raise Denied()
        with closing(self.jobs.db(True)) as db:
            row = w._row(db)
            live = w._load(db,row,datetime.now(timezone.utc))
            if (not live or not live["ready"] or row["state"]!="confirmed"
                    or row["receipt_key"]!=receipt or not row["attempt"]
                    or not w._inbox_row(db,receipt,row["attempt"])):
                raise Denied()

    def preview_review(self, token, receipt, query):
        """New read authorization must be tied to an actual local inbox receipt."""
        with self.lock:
            w = self._authorized(token)
            with w.lock,self.jobs.host.lock,self.jobs.store.lock:
                self._confirmed_receipt(w,receipt)
                if self.review is None:
                    self.review = ChangedSourceReview(w)
                self.review_receipt = receipt
                return self.review.preview(query)

    def decide_review(self, token, nonce, *, confirmed, send_one):
        with self.lock:
            w = self._authorized(token)
            try:
                if self.review is None:
                    raise Denied()
                with w.lock,self.jobs.host.lock,self.jobs.store.lock:
                    self._confirmed_receipt(w,self.review_receipt)
                    return self.review.decide(nonce,confirmed=confirmed,send_one=send_one)
            finally:
                # 一次业务阅读或取消后释放原会话，不重新延长60秒范围。
                self.close()

    def revoke(self, token):
        with self.lock:
            self._authorized(token)
            self.close()
            return dict(state="revoked")

    def close(self):
        with self.lock:
            self._frame = self.pending = self.active = None
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            if self.review is not None:
                self.review.cancel()
            self.review = self.review_receipt = self.refresh_job = None
            self.mode = self.deadline = None
            if self.watch is not None:
                self.watch.close()
                self.watch = None
