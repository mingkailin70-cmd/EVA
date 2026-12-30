"""Host-only, single registered source observation from a sealed refresh receipt."""
from datetime import datetime, timezone
import re
from threading import Lock
from time import monotonic


class FileRefreshObservation:
    """Only an explicitly approved host may create this short-lived receipt adapter."""
    def __init__(self,jobs,owner,session,task,project,file_id,sha256,generation,watch_id,current,seconds=60):
        if (not all(type(x) is str and 1<=len(x)<=128 for x in (owner,session,task,project,generation,watch_id))
                or not isinstance(file_id,str) or not re.fullmatch(r"[0-9a-f]{24}",file_id)
                or not isinstance(sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",sha256)
                or not callable(current) or type(seconds) is not int or not 1<=seconds<=60):
            raise ValueError("invalid_file_scope")
        self.binding=(owner,session,task,project,file_id,sha256,generation,watch_id)
        self.current=current
        self.jobs=jobs
        self.until=monotonic()+seconds
        self.used=False
        self.lock=Lock()
        self._guard()
        # 只读已登记元数据；必须与用户刚确认的文件和旧版本完全一致。
        key,gen,catalog=jobs.store.source_catalog(owner)
        matches=[x["file"] for x in catalog["files"] if x["fileId"]==file_id and x["sha256"]==sha256]
        if key!=project or gen!=generation or len(matches)!=1:raise PermissionError("file_scope_changed")
        self.name=matches[0]
        self._guard()

    def _guard(self):
        try:active=self.current(*self.binding) is True
        except Exception:active=False
        if not active or monotonic()>=self.until:raise PermissionError("file_scope_expired")

    def observe(self,send_one):
        """One host delivery, protected by the existing receipt/ACL first-byte fence."""
        with self.lock:
            if self.used:raise PermissionError("file_observation_used")
            self.used=True
        self._guard()
        owner,_,_,project,file_id,sha,base,watch_id=self.binding
        status,commit=self.jobs.bound_status(owner,project)
        receipt=status.get("sourceChanges")
        state="unavailable"
        target=None
        if (status.get("state")=="completed" and status.get("resultCurrent") is True
                and receipt and receipt["baseGeneration"]==base):
            target=receipt["targetGeneration"]
            row=next((r for r in receipt["files"] if r["file"]==self.name),None)
            if row and row["oldSha256"]==sha:
                state={"modified":"content_changed","removed":"source_changed","replaced":"source_changed"}.get(row["state"],"unavailable")
            elif row is None:
                # 不把遗漏/不可验证的来源视为未变。
                key,gen,catalog=self.jobs.store.source_catalog(owner)
                if key==project and gen==target and any(
                        x["fileId"]==file_id and x["sha256"]==sha for x in catalog["files"]):
                    state="unchanged"
        # 无当前有效刷新收据时不可用；不代表实时磁盘状态。
        result=dict(status=state,watch_id=watch_id,source_revision=base,
                    target_revision=target,observed_at=datetime.now(timezone.utc).isoformat(),
                    observation="registered_refresh_receipt")
        def send():
            self._guard()
            return send_one(result)
        return commit(send)
