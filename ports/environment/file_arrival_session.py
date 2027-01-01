"""Host-only exact output appearance watch; metadata only, no directory scan."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from threading import RLock, Timer
import re
import secrets
import time

from file_copy_port import filename
from goal_host import Denied
from ports.environment.file_notice_outbox import NoticeOutbox, FileNoticeOutbox
from ports.event_notice import _delivery
from project_files import approved_root, open_checked, identity, Close, Refused


class FileArrivalSession(NoticeOutbox):
    """registered(owner, session, task, selection_id) -> (root, root_id, basename, revision).
    Only the trusted local task registry can authorize the exact future path.
    The existing host tick checks one name; existence never means writing completed.
    """
    _inbox_key = FileNoticeOutbox._inbox_key
    _inbox_row = FileNoticeOutbox._inbox_row
    deliver_inbox = FileNoticeOutbox.deliver_inbox
    inbox_item = FileNoticeOutbox.inbox_item

    def __init__(self, jobs, owner, session, task, registered):
        if not callable(registered) or not all(type(s) is str and 0 < len(s) <= 96
                                               for s in (owner, session, task)):
            raise Denied()
        self.jobs, self.owner, self.session, self.task = jobs, owner, session, task
        self.registered = registered
        self.lock = RLock()
        self.mode = "arrival"
        self.pending = self.active = self.timer = self.root_handle = self.file_handle = None
        self.observed = None

    def _scope(self, selection):
        try:
            root, rid, name, revision = self.registered(self.owner, self.session, self.task, selection)
            if (type(root) is not str or type(rid) is not str or not re.fullmatch(r"[0-9a-f]{64}", rid)
                    or type(revision) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", revision)):
                raise Denied()
            return str(approved_root(root)), rid, filename(name), revision
        except Exception:
            raise Denied() from None

    def _epoch(self, db):
        e = self.jobs.epoch(db, self.owner)
        if e is None or self.owner in self.jobs.host.access_pending:
            raise Denied()
        return e

    def _root(self, scope):
        root = approved_root(scope[0])
        handle = open_checked(root, True)
        try:
            if identity(handle) != scope[1]:
                raise Denied()
            return root, handle
        except BaseException:
            Close(handle)
            raise

    @staticmethod
    def _missing(path):
        try:
            path.lstat()
        except FileNotFoundError:
            return True
        return False

    def preview(self, selection):
        if type(selection) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", selection):
            raise Denied()
        with self.lock,self.jobs.host.lock,self.jobs.store.lock,closing(self.jobs.db(True)) as db:
            if self.active is not None:
                raise Denied()
            self.pending = None
            epoch, scope = self._epoch(db), self._scope(selection)
            root, handle = self._root(scope)
            try:
                if not self._missing(root/scope[2]):
                    raise Denied()
            finally:
                Close(handle)
            nonce = secrets.token_hex(24)
            self.pending = (nonce,time.monotonic()+60,selection,scope,epoch)
            return dict(state="preview",nonce=nonce,selection_id=selection,directory=scope[0],
                        filename=scope[2],seconds=60,observation="appearance_only")

    def decide(self, nonce, *, confirmed):
        with self.lock,self.jobs.host.lock,self.jobs.store.lock,closing(self.jobs.db(True)) as db:
            if not self.pending or type(nonce) is not str or nonce != self.pending[0]:
                raise Denied()
            _,until,selection,scope,epoch = self.pending
            self.pending = None
            if confirmed is not True:
                return dict(state="dismissed")
            if time.monotonic() >= until or self._epoch(db) != epoch or self._scope(selection) != scope:
                raise Denied()
            try:
                self.root,self.root_handle = self._root(scope)
                if not self._missing(self.root/scope[2]):
                    raise Denied()
                token = secrets.token_hex(24)
                self.active = token,selection,scope
                self.epoch = epoch
                self.deadline = time.monotonic()+60
                self.binding = (self.owner,self.session,self.task,token,scope[1],scope[2],scope[3])
                self.timer = Timer(60,self._expire,args=(token,))
                self.timer.daemon = True
                self.timer.start()
            except BaseException:
                self.close()
                raise
            return dict(state="enrolled",token=token)

    def _expire(self, token):
        with self.lock:
            if self.active and self.active[0]==token:
                self.close()

    def _guard(self, db):
        try:
            if (not self.active or time.monotonic() >= self.deadline or self._epoch(db)!=self.epoch
                    or self._scope(self.active[1])!=self.active[2]):
                raise Denied()
            root,handle = self._root(self.active[2])
            try:
                if identity(handle)!=identity(self.root_handle):
                    raise Denied()
            finally:
                Close(handle)
            return root/self.active[2][2]
        except Exception:
            self.close()
            raise Denied() from None

    def _capture(self, db):
        path = self._guard(db)
        if self.observed is not None:
            return
        # 只打开单个精确目标的属性句柄，拒绝硬链接、重解析点和目录。
        try:
            if self._missing(path):
                return
            self.file_handle = open_checked(path,metadata_only=True)
            self._guard(db)
            instance = identity(self.file_handle)
            self.observed = (datetime.now(timezone.utc),instance)
        except Exception:
            self.close()
            raise Denied() from None

    def _candidate(self, db, now):
        path = self._guard(db)
        if self.observed is None:
            return None
        try:
            handle = open_checked(path,metadata_only=True)
            try:
                if identity(handle)!=self.observed[1] or identity(self.file_handle)!=self.observed[1]:
                    raise Denied()
            finally:
                Close(handle)
            self._guard(db)
        except Exception:
            self.close()
            raise Denied() from None
        observed,_ = self.observed
        delivery,ready = _delivery(observed,now)
        key = sha256(("arrival-notice-v1:"+self._binding_sha()).encode()).hexdigest()
        return dict(receipt_key=key,watch_id=self.active[0],status="file_appeared",
                    observed_at=observed.isoformat(),delivery=delivery.isoformat(),ready=ready,
                    content="指定输出文件已经出现；未读取内容，未验证写入是否完成。")

    def _target_revision(self, notice):
        return sha256((self.observed[1]+self._binding_sha()).encode()).hexdigest()

    def _load(self, db, row, now):
        n = self._candidate(db,now)
        if (row is None or n is None or row["acl_epoch"]!=self.epoch
                or row["receipt_key"]!=n["receipt_key"] or row["status"]!=n["status"]
                or row["observed_at"]!=n["observed_at"] or row["target_revision"]!=self._target_revision(n)):
            return None
        return n

    def _authorized(self, token):
        if type(token) is not str or not self.active or token!=self.active[0]:
            raise Denied()

    def check(self, token):
        with self.lock,self.jobs.host.lock,self.jobs.store.lock:
            self._authorized(token)
            with closing(self.jobs.db(True)) as db:
                self._capture(db)
            if self.observed is None:
                return dict(state="awaiting_file")
            status = self.queue()
            if status and status["state"]!="confirmed":
                status = self.deliver_inbox()
            if status and status["state"]=="confirmed":
                item = self.inbox_item()
                if item:
                    return dict(state="unread",**item)
            return dict(state=status["state"] if status else "no_notice")

    def acknowledge(self, token, receipt):
        with self.lock,self.jobs.host.lock,self.jobs.store.lock:
            self._authorized(token)
            result = self.inbox_item(acknowledge=receipt)
            if not result:
                raise Denied()
            self.close()
            return result

    def revoke(self, token):
        with self.lock:
            self._authorized(token)
            self.close()
            return dict(state="revoked")

    def close(self):
        with self.lock:
            self.pending = self.active = self.observed = None
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            for attr in ("file_handle","root_handle"):
                handle = getattr(self,attr)
                if handle is not None:
                    Close(handle)
                    setattr(self,attr,None)
