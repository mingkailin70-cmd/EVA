"""Durable file notice adapter; local host only, no notification transport."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import secrets
import sqlite3

from goal_host import Denied
from ports.environment.file_notice_watch import FileNoticeWatch, initialize as initialize_claims
from ports.event_notice import pending_file_notices, pending_metadata_notices


def initialize(db):
    initialize_claims(db)
    # 只保存绑定指纹、非正文状态及不透明收据；不登记文件名、路径或内容。
    db.execute("""CREATE TABLE IF NOT EXISTS file_notice_outbox(
        owner TEXT NOT NULL, binding_sha TEXT NOT NULL, acl_epoch INTEGER NOT NULL,
        receipt_key TEXT NOT NULL, status TEXT NOT NULL,
        target_revision TEXT, observed_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','uncertain','confirmed')),
        attempt TEXT, PRIMARY KEY(owner,binding_sha), UNIQUE(owner,receipt_key))""")


    # Only opaque routing/receipt fields live here. Reconstruct display text
    # from the still-authorized observation at read time.
    db.execute("""CREATE TABLE IF NOT EXISTS file_notice_inbox(
        owner TEXT NOT NULL, binding_sha TEXT NOT NULL, acl_epoch INTEGER NOT NULL,
        receipt_key TEXT NOT NULL, attempt TEXT NOT NULL, opened INTEGER NOT NULL DEFAULT 0
        CHECK(opened IN (0,1)), PRIMARY KEY(owner,receipt_key), UNIQUE(attempt))""")


class NoticeOutbox:
    """Shared host-only durable dispatch state machine. Subclasses supply live evidence guards."""

    def _binding_sha(self):
        return sha256(json.dumps([self.mode, *self.binding], separators=(",", ":"),
                                  ensure_ascii=False).encode()).hexdigest()

    def _row(self, db):
        return db.execute("""SELECT * FROM file_notice_outbox
            WHERE owner=? AND binding_sha=?""",
            (self.binding[0], self._binding_sha())).fetchone()

    def _verify_transition(self, db, previous, state, attempt):
        # A trigger can suppress or rewrite a transition without raising.
        # Verify the claim and outbox together before the transaction commits.
        expected = dict(previous)
        expected.update(state=state, attempt=attempt)
        actual = self._row(db)
        claim = db.execute("SELECT 1 FROM file_notice_claims WHERE owner=? AND receipt_key=?",
                           (previous["owner"], previous["receipt_key"])).fetchone()
        if actual is None or dict(actual) != expected or bool(claim) != (state != "pending"):
            raise sqlite3.IntegrityError("notice_transition_not_persisted")

    def queue(self, now=None):
        """Retry persistence of the same in-memory observation after a DB failure."""
        now = now or datetime.now(timezone.utc)
        owner = self.binding[0]
        with self.lock, self.jobs.host.lock, self.jobs.store.lock, closing(self.jobs.db(True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            n = self._candidate(db, now)
            if n is None:
                return None
            db.execute("""INSERT OR IGNORE INTO file_notice_outbox
                (owner,binding_sha,acl_epoch,receipt_key,status,target_revision,observed_at,state)
                VALUES(?,?,?,?,?,?,?,'pending')""",
                (owner,self._binding_sha(),self.epoch,n["receipt_key"],n["status"],
                 self._target_revision(n),n["observed_at"]))
            row = self._row(db)
            if (row is None or row["acl_epoch"] != self.epoch
                    or row["receipt_key"] != n["receipt_key"]):
                return None
            if row["status"] != n["status"]:
                # 同一绑定出现冲突观察时不挑选任何一个发送。
                db.execute("""UPDATE file_notice_outbox SET state='uncertain'
                    WHERE owner=? AND binding_sha=? AND state='pending'""",(owner,self._binding_sha()))
                return None
            if self._load(db, row, now) is None:
                return None
            return {"state":row["state"],"receipt_key":row["receipt_key"]}

    def status(self, now=None):
        now = now or datetime.now(timezone.utc)
        with self.lock,self.jobs.host.lock,self.jobs.store.lock,closing(self.jobs.db(True)) as db:
            row = self._row(db)
            if self._load(db,row,now) is None:
                return None
            # 不返回待投递内容；仅可信控制器可用尝试编号查询本地回执。
            return dict(state=row["state"], receipt_key=row["receipt_key"], attempt=row["attempt"])

    def _take(self, now=None):
        """Commit uncertain BEFORE returning a payload to the trusted dispatcher."""
        now = now or datetime.now(timezone.utc)
        owner = self.binding[0]
        with self.lock,self.jobs.host.lock,self.jobs.store.lock,closing(self.jobs.db(True)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db)
            n = self._load(db,row,now)
            if not n or not n["ready"] or row["state"]!="pending":
                return None
            inserted = db.execute("""INSERT OR IGNORE INTO file_notice_claims
                (owner,receipt_key,claimed_at) VALUES(?,?,?)""",
                (owner,n["receipt_key"],now.isoformat())).rowcount
            attempt = secrets.token_hex(16) if inserted == 1 else None
            # 旧版已认领但不知是否送达，禁止把它当成未投递或再次发送。
            db.execute("""UPDATE file_notice_outbox SET state='uncertain',attempt=?
                WHERE owner=? AND binding_sha=? AND state='pending'""",
                (attempt,owner,self._binding_sha()))
            self._verify_transition(db,row,"uncertain",attempt)
            return dict(n,attempt=attempt) if attempt is not None else None

    def dispatch(self, local_receiver, now=None):
        """Hand off under the existing fence, after the uncertain state commits."""
        if not callable(local_receiver):
            raise ValueError("trusted_local_receiver_required")
        now = now or datetime.now(timezone.utc)
        with self.lock,self.jobs.host.lock,self.jobs.store.lock:
            n = self._take(now)
            if n is None:
                return None
            result = dict(state="uncertain", receipt_key=n["receipt_key"], attempt=n["attempt"])
            with closing(self.jobs.db(True)) as db:
                row = self._row(db)
                latest = self._load(db,row,now)
                if not latest or not latest["ready"] or row["attempt"]!=n["attempt"]:
                    return None
            # 只给可信本地同步接收端；尚未取得其持久回执，不能确认送达。
            try:
                local_receiver(self.binding[0],n)
            except Exception:
                result["reason"] = "receiver_outcome_unknown"
            return result

    def reconcile(self, receipt_status, now=None):
        """Resolve only a trusted LOCAL receipt for this attempt.

        confirmed = accepted durably by the intended receiver.
        not_accepted = authoritative proof this attempt was not and cannot be
        accepted (including in-flight work). Unknown/exception stays uncertain.
        A timeout or ordinary transport error is NOT not_accepted.
        """
        if not callable(receipt_status):
            raise ValueError("trusted_receipt_required")
        now = now or datetime.now(timezone.utc)
        owner = self.binding[0]
        with self.lock,self.jobs.host.lock,self.jobs.store.lock,closing(self.jobs.db(True)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db)
            n = self._load(db,row,now)
            if not n or row["state"]!="uncertain" or not row["attempt"]:
                return None
            try:
                result = receipt_status(owner,row["receipt_key"],row["attempt"])
            except Exception:
                result = None
            if self._load(db,row,now) is None:
                return None
            if result=="confirmed":
                state = "confirmed"
            elif result=="not_accepted":
                state = "pending"
                db.execute("DELETE FROM file_notice_claims WHERE owner=? AND receipt_key=?",
                           (owner,row["receipt_key"]))
            else:
                return "uncertain"
            db.execute("""UPDATE file_notice_outbox SET state=?,attempt=?
                WHERE owner=? AND binding_sha=? AND state='uncertain'""",
                (state,None if state=="pending" else row["attempt"],owner,self._binding_sha()))
            self._verify_transition(db,row,state,None if state=="pending" else row["attempt"])
            return state

    def claim(self, now=None):
        # 可靠模式必须走 dispatch + reconcile，不提供会把认领误作送达的旧接口。
        raise Denied()


class FileNoticeOutbox(NoticeOutbox, FileNoticeWatch):
    """Use the existing observer and guards, with a durable local handoff.

    Only a trusted controller may reconstruct the exact original binding and ACL
    subscription; its current callback must permanently reject revoked watch IDs.
    No serialized event or transport result is accepted from the model/UI.
    """

    def _inbox_key(self, key, attempt):
        return (self.binding[0], self._binding_sha(), self.epoch, key, attempt)

    def _inbox_row(self, db, key, attempt):
        return db.execute("""SELECT opened FROM file_notice_inbox
            WHERE owner=? AND binding_sha=? AND acl_epoch=? AND receipt_key=? AND attempt=?""",
            self._inbox_key(key, attempt)).fetchone()

    def check_inbox(self, *, now=None):
        """Trusted host tick after enrollment. Observe once, then only reconcile.

        A metadata tick consumes the one-shot observation. A refresh tick is
        invoked by the host after the selected project refresh has finished.
        No polling thread or implicit re-enrollment is created.
        """
        with self.lock:
            if self.closed:
                raise Denied()
            if not self.captured:
                self.capture()
            status = self.status(now)
            if not status:
                return None
            if status["state"] != "confirmed":
                status = self.deliver_inbox(now)
            if not status:
                return None
            if status["state"] == "confirmed":
                item = self.inbox_item(now=now)
                return dict(state="unread", **item) if item else None
            return dict(state=status["state"])

    def deliver_inbox(self, now=None):
        """Host-only. Acceptance into this inbox is not a desktop alert or a user read."""
        def receive(owner, notice):
            with closing(self.jobs.db(True)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = self._row(db)
                live = self._load(db, row, now or datetime.now(timezone.utc))
                if (owner != self.binding[0] or not live or not live["ready"]
                        or row["state"] != "uncertain" or row["attempt"] != notice["attempt"]
                        or live["receipt_key"] != notice["receipt_key"]):
                    raise Denied()
                db.execute("""INSERT INTO file_notice_inbox
                    (owner,binding_sha,acl_epoch,receipt_key,attempt) VALUES(?,?,?,?,?)""",
                    self._inbox_key(row["receipt_key"], row["attempt"]))

        def receipt(owner, key, attempt):
            with closing(self.jobs.db(True)) as db:
                if owner == self.binding[0] and self._inbox_row(db, key, attempt):
                    return "confirmed"
            return "unknown"

        self.dispatch(receive, now)
        # Crash recovery never repeats an uncertain dispatch.
        self.reconcile(receipt, now)
        status = self.status(now)
        if status and status["state"] == "confirmed":
            if receipt(self.binding[0], status["receipt_key"], status["attempt"]) != "confirmed":
                return None
        return status

    def inbox_item(self, *, now=None, acknowledge=None):
        """Return one current unread entry, or mark that exact entry read."""
        with self.lock, self.jobs.host.lock, self.jobs.store.lock, closing(self.jobs.db(True)) as db, db:
            db.execute("BEGIN IMMEDIATE" if acknowledge is not None else "BEGIN")
            row = self._row(db)
            live = self._load(db, row, now or datetime.now(timezone.utc))
            if not live or not live["ready"] or row["state"] != "confirmed":
                return None
            key, attempt = row["receipt_key"], row["attempt"]
            item = self._inbox_row(db, key, attempt)
            if not attempt or not item or item[0] != 0:
                return None
            if acknowledge is None:
                return dict(receipt_key=key, content=live["content"])
            if type(acknowledge) is not str or acknowledge != key:
                return None
            changed = db.execute("""UPDATE file_notice_inbox SET opened=1
                WHERE owner=? AND binding_sha=? AND acl_epoch=? AND receipt_key=?
                AND attempt=? AND opened=0""", self._inbox_key(key, attempt)).rowcount
            check = self._inbox_row(db, key, attempt)
            if changed != 1 or not check or check[0] != 1 or not self._load(db, self._row(db), now or datetime.now(timezone.utc)):
                raise Denied()
            return dict(receipt_key=key, opened=True)

    def _target_revision(self, notice):
        return self.event.get("target_revision")

    def _candidate(self, db, now):
        if self.event is None or not self._grant(db) or self.enabled() is not True:
            return None
        factory = pending_metadata_notices if self.mode == "metadata" else pending_file_notices
        notices = factory([self.event], now=now,
            authorized=lambda *args: self._source(db, *args),
            subscribed=lambda wid, status: self.subscribed(self.binding, status),
            enabled=True)
        if not notices:
            return None
        n = notices[0]
        if (self.enabled() is not True or self.subscribed(self.binding, n["status"]) is not True
                or not self._source(db, self.event["watch_id"], self.event["source_revision"],
                                    self.event.get("target_revision"))):
            return None
        return n

    def _load(self, db, row, now):
        if row is None or row["acl_epoch"] != self.epoch or not self._grant(db):
            return None
        event = dict(status=row["status"], watch_id=self.binding[-1],
                     source_revision=self.binding[4], observed_at=row["observed_at"],
                     observation="file_metadata_only" if self.mode=="metadata" else "registered_refresh_receipt")
        if self.mode == "refresh":
            event["target_revision"] = row["target_revision"]
        elif row["target_revision"] is not None:
            return None
        self.event = event
        notice = self._candidate(db, now)
        if notice is None or notice["receipt_key"] != row["receipt_key"]:
            self.event = None
            return None
        return notice

    def capture(self):
        # 先完成现有可信观察，再在同一授权锁内耐久化；只有提交后才报告排队。
        with self.lock, self.jobs.host.lock, self.jobs.store.lock:
            super().capture()
            return self.queue()

    @classmethod
    def restore(cls, jobs, binding, current, subscribed, enabled, *, mode, now=None):
        """Host restores only an exact prior enrollment, never reopens a file."""
        now = now or datetime.now(timezone.utc)
        binding = tuple(binding)
        if len(binding) != 8 or not all(type(x) is str and 1 <= len(x) <= 128 for x in binding):
            raise ValueError("invalid_file_notice_scope")
        obj = cls.__new__(cls)
        obj._scope(jobs,binding,current,subscribed,enabled,mode)
        obj.captured = True
        with jobs.host.lock,jobs.store.lock,closing(jobs.db(True)) as db:
            row = obj._row(db)
            obj.epoch = row["acl_epoch"] if row is not None else None
            if obj._load(db,row,now) is None:
                raise Denied()
        return obj
