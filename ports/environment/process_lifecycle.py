"""Host-only, one authorized process identity. No enumeration or background loop."""
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime, timezone
import re
import threading
import time

# Match desktop_port.window_identity's .NET ticks (100 ns since 0001-01-01).
_EPOCH = 504911232000000000
_ACCESS = 0x1000 | 0x100000  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE

class _WindowsProcess:
    def __init__(self):
        self.k = c.WinDLL("kernel32", use_last_error=True)
        for name, args, result in (
            ("OpenProcess", [w.DWORD,w.BOOL,w.DWORD], w.HANDLE),
            ("CloseHandle", [w.HANDLE], w.BOOL),
            ("GetProcessTimes", [w.HANDLE]+[c.POINTER(w.FILETIME)]*4, w.BOOL),
            ("WaitForSingleObject", [w.HANDLE,w.DWORD], w.DWORD),
            ("GetExitCodeProcess", [w.HANDLE,c.POINTER(w.DWORD)], w.BOOL),
        ):
            f = getattr(self.k,name); f.argtypes=args; f.restype=result

    def open(self,pid):
        h=self.k.OpenProcess(_ACCESS,False,pid)
        if not h: raise OSError(c.get_last_error(),"process_unavailable")
        return h

    def created(self,h):
        values=[w.FILETIME() for _ in range(4)]
        if not self.k.GetProcessTimes(h,*(c.byref(x) for x in values)):
            raise OSError(c.get_last_error(),"identity_unavailable")
        return (values[0].dwHighDateTime<<32|values[0].dwLowDateTime)+_EPOCH

    def observe(self,h):
        state=self.k.WaitForSingleObject(h,0)
        if state==258: return {"status":"running"}
        if state!=0: return {"status":"unavailable","reason":"wait_failed"}
        code=w.DWORD()
        if not self.k.GetExitCodeProcess(h,c.byref(code)):
            return {"status":"exited_unknown","reason":"exit_code_unavailable"}
        return {"status":"completed" if code.value==0 else "failed","exit_code":code.value}

    def close(self,h):
        self.k.CloseHandle(h)


class ProcessObservation:
    """Bounded interactive scope; host supplies approved PID and identity, not model text.

    current(owner, session, task) must confirm the same live grant. An open
    handle pins the original Windows process even if the PID is recycled.
    An unavailable PID before binding is not evidence of exit.
    """
    def __init__(self,owner,session,task,current,*,watch_id,source_revision,pid,started,seconds=60):
        if (not all(type(x) is str and 1<=len(x)<=96 for x in (owner,session,task))
                or not all(type(x) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",x) for x in (watch_id,source_revision))
                or not callable(current) or type(pid) is not int or not 0<pid<=0xffffffff
                or type(started) is not int or started<=_EPOCH
                or type(seconds) is not int or not 1<=seconds<=60):
            raise ValueError("invalid_process_scope")
        self.binding=(owner,session,task)
        self.current=current
        self.watch_id=watch_id
        self.source_revision=source_revision
        self.pid=pid
        self.started=started
        self.until=time.monotonic()+seconds
        self.lock=threading.RLock()
        self.closed=False
        self.handle=None
        self.backend=None
        self._guard()
        self.backend=_WindowsProcess()
        self._guard()

    def _guard(self):
        try: active=self.current(*self.binding) is True
        except Exception: active=False
        if self.closed or not active or time.monotonic()>=self.until:
            self.close()
            raise PermissionError("process_scope_expired")

    def observe(self):
        with self.lock:
            self._guard()
            try:
                if self.handle is None:
                    self.handle=self.backend.open(self.pid)
                    if self.backend.created(self.handle)!=self.started:
                        result={"status":"source_changed"}
                    else:
                        result=self.backend.observe(self.handle)
                else:
                    result=self.backend.observe(self.handle)
            except OSError:
                result={"status":"unavailable","reason":"identity_or_access_unavailable"}
            # Scope can be revoked during an OS call; never return a stale result.
            self._guard()
            if result["status"] in ("unavailable","source_changed"):
                self.close()
            return dict(result,watch_id=self.watch_id,source_revision=self.source_revision,
                        observed_at=datetime.now(timezone.utc).isoformat())

    def close(self):
        with self.lock:
            self.closed=True
            if self.handle is not None:
                self.backend.close(self.handle)
                self.handle=None

    def __enter__(self):
        self._guard()
        return self

    def __exit__(self,*_):
        self.close()