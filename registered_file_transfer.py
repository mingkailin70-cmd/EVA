"""One trusted local two-directory copy and optional confirmed reversible recovery."""
from contextlib import closing
from threading import RLock, Timer
import re
import time

from goal_host import Denied
from file_copy_port import FileCopy
from file_rename_port import FileCopyUndo,recovery_name
from project_files import approved_root,open_checked,Close,identity


class RegisteredFileTransfer:
    """Host-only. The existing native picker must explicitly approve both roots.

    registered(owner,session,task,selection_id) returns exact source and destination
    root identities, selected filenames and a live revision; never use a client path.
    No folder traversal, new storage, or automatic retries.
    """

    def __init__(self,jobs,owner,session,task,registered):
        if not callable(registered) or not all(type(x) is str and 1<=len(x)<=96
                                               for x in (owner,session,task)):
            raise Denied()
        self.jobs,self.binding,self.registered=jobs,(owner,session,task),registered
        self.lock=RLock()
        self.state="new"
        self.deadline=self.selection_id=self.scope=self.copy=self.undo=self.receipt=self.timer=None

    def _scope(self,db,selection_id):
        try:
            value=self.registered(*self.binding,selection_id)
        except Exception:
            raise Denied() from None
        names={"source_root","source_root_id","source","source_file_id","source_sha256","destination_root",
               "destination_root_id","target","revision"}
        if type(value) is not dict or set(value)!=names or any(type(x) is not str or not x for x in value.values()):
            raise Denied()
        if (any(not re.fullmatch(r"[a-f0-9]{64}",value[k])
                for k in ("source_root_id","source_file_id","source_sha256","destination_root_id"))
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",value["revision"])):
            raise Denied()
        epoch=self.jobs.epoch(db,self.binding[0])
        if epoch is None or self.binding[0] in self.jobs.host.access_pending:
            raise Denied()
        return dict(value),epoch

    def _guard(self,db):
        if (self.state in ("new","closed") or time.monotonic()>=self.deadline
                or self._scope(db,self.selection_id)!=self.scope):
            raise Denied()

    def _live(self,owner):
        try:
            if owner!=self.binding[0]:return False
            with self.jobs.host.lock,closing(self.jobs.db(True)) as db:
                self._guard(db)
            return True
        except Exception:
            return False

    def preview(self,selection_id):
        if type(selection_id) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",selection_id):
            raise Denied()
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            if self.state!="new":raise Denied()
            db.execute("BEGIN IMMEDIATE")
            self.scope=self._scope(db,selection_id)
            self.selection_id=selection_id
            self.deadline=time.monotonic()+60
            self.state="preparing"
            value,_=self.scope
            try:
                self.copy=FileCopy(self.binding[0],value["source_root"],value["source"],
                    value["target"],self._live,destination=value["destination_root"],
                    expected_root_ids=(value["source_root_id"],value["destination_root_id"]),
                    expected_source=(value["source_file_id"],value["source_sha256"]))
                self.state="preview"
                result=self.copy.preview(self.binding[0])
                self.timer=Timer(max(0,self.deadline-time.monotonic()),self.close)
                self.timer.daemon=True
                self.timer.start()
                return dict(state="preview",**result)
            except BaseException:
                self.close()
                raise

    def confirm(self,token,*,confirmed):
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            if self.state!="preview" or type(token) is not str or self.copy.token!=token:
                raise Denied()
            if confirmed is not True:
                self.close()
                return dict(state="dismissed")
            db.execute("BEGIN IMMEDIATE")
            try:
                self._guard(db)
                self.state="saving"
                result=self.copy.confirm(self.binding[0],token)
                self.copy=None
                # 只有现有原生复制读回确认的真实实例回执可用于撤销。
                self.receipt=result.pop("local_copy_receipt",None)
                self.state="copied"
                if self.receipt is None:
                    self.close()
                return result
            except BaseException:
                self.close()
                raise

    def preview_undo(self):
        """Non-destructive existing copy undo: rename only the verified new copy."""
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            if self.state!="copied" or self.receipt is None:raise Denied()
            db.execute("BEGIN IMMEDIATE")
            try:
                self._guard(db)
                value,_=self.scope
                root=approved_root(value["destination_root"])
                handle=open_checked(root,True)
                try:
                    if identity(handle)!=self.receipt["root_id"]:raise Denied()
                    def live(owner):return self._live(owner)
                    def check_copy(pinned):
                        # 已核证的副本身份必须在任何内容读取之前匹配。
                        if identity(pinned)!=self.receipt["file_id"]:raise Denied()
                    live.source_check=check_copy
                    self.undo=FileCopyUndo(self.binding[0],root,self.receipt["target"],
                        recovery_name(self.receipt["target"]),live,self.receipt)
                finally:
                    Close(handle)
                self.state="undo_preview"
                return dict(state="preview",destination_directory=value["destination_root"],
                            **self.undo.preview(self.binding[0]))
            except BaseException:
                self.close()
                raise

    def confirm_undo(self,token,*,confirmed):
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            if self.state!="undo_preview" or type(token) is not str or self.undo.token!=token:
                raise Denied()
            if confirmed is not True:
                self.close()
                return dict(state="dismissed")
            db.execute("BEGIN IMMEDIATE")
            try:
                self._guard(db)
                return self.undo.confirm(self.binding[0],token)
            finally:
                self.close()

    def close(self):
        with self.lock:
            self.state="closed"
            for job in (self.copy,self.undo):
                if job is not None:job.cancel(self.binding[0])
            self.copy=self.undo=self.receipt=self.scope=self.selection_id=None
            if self.timer is not None:
                self.timer.cancel()
                self.timer=None
