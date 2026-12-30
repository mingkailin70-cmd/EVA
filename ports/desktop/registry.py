"""工作台只创建短时请求。本机前台选择器独立持有应用、窗口和草稿。"""
import secrets
import threading
import time
from .native_handoff import NativePreviewHandoff
from .selected_host import SelectedDesktop


class PreviewRegistry:
    def __init__(self, picker, *, allow_write=False):
        self.picker = picker
        self.allow_write = allow_write is True
        self.jobs = {}
        self.receipts = {}
        self.lock = threading.Lock()

    def _current(self, owner, session, task):
        with self.lock:
            job = self.jobs.get(task)
            return job is not None and job.binding == (owner, session, task) and time.monotonic() < job.end

    def request(self, session, data):
        if data == {"action":"confirm"}:
            task = secrets.token_urlsafe(24)
            binding = (session, session, task)
            job = NativePreviewHandoff(binding, self._current)
            with self.lock:
                if len(self.jobs) >= 8 or any(j.binding[1] == session for j in self.jobs.values()):
                    raise PermissionError()
                self.jobs[task] = job
            try:
                result = job.browser_confirm(binding)
                # 仅登记回调。不能由网页选择前台应用或读取控件。
                self.picker.offer(task, lambda *args: self._selected(job, *args),
                                  cancel=lambda: self._remove(job, local=True),
                                  recover=lambda: self._recover(job))
                timer = threading.Timer(60, self._remove, args=(job,))
                timer.daemon = True
                job.timer = timer
                timer.start()
                return dict(result, id=task)
            except Exception:
                self._remove(job)
                raise
        if (set(data) != {"action","id"} or data["action"] not in ("status","cancel")
                or type(data["id"]) is not str):
            raise ValueError()
        task=data["id"]
        with self.lock:
            job=self.jobs.get(task)
            receipt=self._receipt(session,task,data["action"])
        if receipt is not None:
            return receipt
        if not job or job.binding != (session,session,task):
            raise PermissionError()
        if data["action"]=="cancel":
            return self._remove(job) or dict(state="cancelled",writes=None)
        try:
            return job.status(job.binding)
        except PermissionError:
            with self.lock:
                receipt=self._receipt(session,task,data["action"])
            if receipt is not None:
                return receipt
            raise

    def _receipt(self, session, task, action):
        entry=self.receipts.get(task)
        if not entry:
            return None
        owner, deadline, result = entry
        if time.monotonic() >= deadline:
            self.receipts.pop(task,None)
            return None
        if owner != session:
            raise PermissionError()
        if action == "cancel":
            self.receipts.pop(task,None)
            return dict(state="cancelled",writes=result["writes"])
        return dict(result)

    def _remove(self, job, *, local=False):
        task = job.binding[2]
        with self.lock:
            if self.jobs.pop(task,None) is not job:
                return
            if local:
                # Only a bounded receipt; the native grant was already removed.
                now=time.monotonic()
                self.receipts={k:v for k,v in self.receipts.items() if v[1]>now}
                if len(self.receipts)>=8:
                    self.receipts.pop(next(iter(self.receipts)))
                self.receipts[task]=(job.binding[1],now+30,dict(state="revoking",writes=None))
        if hasattr(job, "timer"):
            job.timer.cancel()
        result = job.cancel(job.binding)
        self.picker.discard(task)
        if local:
            with self.lock:
                entry=self.receipts.get(task)
                if entry and entry[1]>time.monotonic():
                    self.receipts[task]=(entry[0],entry[1],result)
        return result

    def _selected(self, job, hwnd, pin, control, proposal, expected_identity=None):
        # 选择器只交接显式授权的自有草稿目标；任何失败都消费此次选择。
        with job.lock:
            job._check(job.binding)
            if job.state != 'await_native' or job.claimed:
                raise PermissionError()
            job.claimed = True
        selection = None
        try:
            selection = SelectedDesktop(*job.binding, self._current, hwnd, pin)
            if expected_identity is not None and selection.identity != expected_identity:
                raise PermissionError("foreground_identity_changed")
            selection.select(control, proposal, owned_draft=True)
            return job.native_preview(job.binding, selection, allow_write=self.allow_write)
        except Exception:
            with job.lock:
                if job.state == 'await_native':
                    job.state = 'failed'
            raise
        finally:
            if selection is not None:
                selection.close()

    def _recover(self, job):
        # 只有本机提交结果未知才可重新选择；仍受原任务凭据和时限约束。
        with job.lock:
            job._check(job.binding)
            check = job._readback
            if job.state != "write_uncertain" or check is None:
                return None
            check.guard()
            return (lambda *args: self._readback(job, *args), min(job.end, check.until))

    def _readback(self, job, hwnd, pin, control, proposal, identity):
        if proposal is not None:
            raise PermissionError("readback_only")
        selection = SelectedDesktop(*job.binding, self._current, hwnd, pin)
        try:
            if selection.identity != identity:
                raise PermissionError("foreground_identity_changed")
            selection.select(control, None, owned_draft=True)
            return job.native_readback(job.binding, selection, local_confirmed=True)
        finally:
            selection.close()
