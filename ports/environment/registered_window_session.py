"""Explicit short-lived registered-window metadata; no screen capture or UIA action."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from threading import RLock, Timer
import ctypes as c
from ctypes import wintypes as w
import re
import secrets
import time

from goal_host import Denied
from ports.desktop import desktop_port as native

_u=c.WinDLL("user32",use_last_error=True)
for name,args,result in (
    ("IsWindow",[w.HWND],w.BOOL),
    ("IsWindowVisible",[w.HWND],w.BOOL),
    ("IsIconic",[w.HWND],w.BOOL),
    ("GetAncestor",[w.HWND,w.UINT],w.HWND),
    ("GetWindowTextW",[w.HWND,w.LPWSTR,c.c_int],c.c_int),
):
    function=getattr(_u,name)
    function.argtypes=args
    function.restype=result


def _visibility(hwnd):
    # 不读取其他前台窗口的任何标题、进程身份或控件。
    if not _u.IsWindow(hwnd):
        return "window_closed"
    if native.u.GetForegroundWindow()!=hwnd:
        return "foreground_left"
    if _u.GetAncestor(hwnd,2)!=hwnd:
        return "identity_changed"
    if not _u.IsWindowVisible(hwnd) or _u.IsIconic(hwnd):
        return "window_hidden"
    return "foreground_visible"


def _title(hwnd):
    # 只取选定顶层窗口的标题，不调用 UIA/WM_GETTEXT 读取子控件。
    buf=c.create_unicode_buffer(513)
    count=_u.GetWindowTextW(hwnd,buf,len(buf))
    if not 0<=count<512 or (buf.value and not buf.value.isprintable()):
        raise Denied()
    return buf.value


class RegisteredWindowSession:
    """Trusted host connects the existing approved picker/registry.

    registered(owner,session,task,registration_id) must return (identity,revision)
    only for a currently approved exact window instance and installation pin.
    It must never resolve a client/model-supplied HWND. The host invalidates the
    registration on takeover, window replacement or its own grant revocation.
    """

    def __init__(self,jobs,owner,session,task,registered):
        if not callable(registered) or not all(type(x) is str and 1<=len(x)<=96
                                               for x in (owner,session,task)):
            raise Denied()
        self.jobs,self.binding,self.registered=jobs,(owner,session,task),registered
        self.lock=RLock()
        self.pending=self.active=self.timer=self.last=None

    def _scope(self,db,registration_id):
        try:
            identity,revision=self.registered(*self.binding,registration_id)
        except Exception:
            raise Denied() from None
        if (type(identity) is not dict or set(identity)!={"hwnd","pid","started","image"}
                or any(type(identity[k]) is not int or identity[k]<=0 for k in ("hwnd","pid","started"))
                or type(identity["image"]) is not str or not identity["image"]
                or type(revision) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",revision)):
            raise Denied()
        epoch=self.jobs.epoch(db,self.binding[0])
        if epoch is None or self.binding[0] in self.jobs.host.access_pending:
            raise Denied()
        return dict(identity),revision,epoch

    def preview(self,registration_id):
        if type(registration_id) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",registration_id):
            raise Denied()
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            if self.active is not None:
                raise Denied()
            self.pending=None
            scope=self._scope(db,registration_id)
            nonce=secrets.token_hex(24)
            self.pending=(nonce,time.monotonic()+15,registration_id,scope)
            return dict(state="preview",nonce=nonce,registration_id=registration_id,
                        mode="window_title_visibility",seconds=15)

    def decide(self,nonce,*,confirmed):
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            if type(nonce) is not str or not self.pending or self.pending[0]!=nonce:
                raise Denied()
            _,deadline,registration_id,scope=self.pending
            self.pending=None
            if confirmed is not True:
                return dict(state="dismissed")
            db.execute("BEGIN IMMEDIATE")
            if time.monotonic()>=deadline or self._scope(db,registration_id)!=scope:
                raise Denied()
            identity=scope[0]
            try:
                matching=(native.window_identity(identity["hwnd"])==identity and
                          _visibility(identity["hwnd"])=="foreground_visible")
            except (native.Denied,OSError):
                matching=False
            if (not matching or time.monotonic()>=deadline
                    or self._scope(db,registration_id)!=scope):
                raise Denied()
            token=secrets.token_hex(24)
            until=time.monotonic()+15
            self.active=(token,until,registration_id,scope)
            self.last=None
            self.timer=Timer(max(0,until-time.monotonic()),self._expire,args=(token,))
            self.timer.daemon=True
            self.timer.start()
            return dict(state="enrolled",token=token)

    def _expire(self,token):
        with self.lock:
            if self.active and self.active[0]==token:
                self.close()

    def _guard(self,db,token):
        if type(token) is not str or self.active is None or self.active[0]!=token:
            raise Denied()
        _,until,registration_id,scope=self.active
        try:
            if time.monotonic()>=until or self._scope(db,registration_id)!=scope:
                raise Denied()
        except Denied:
            self.close()
            raise
        return registration_id,scope[0]

    @staticmethod
    def _same(identity):
        try:
            return native.window_identity(identity["hwnd"])==identity
        except (native.Denied,OSError):
            return False

    def check(self,token,send_one):
        """One existing host tick. Only changed metadata is delivered; no polling loop."""
        if not callable(send_one):
            raise Denied()
        with self.lock,self.jobs.host.lock,closing(self.jobs.db(True)) as db:
            db.execute("BEGIN IMMEDIATE")
            registration_id,identity=self._guard(db,token)
            hwnd=identity["hwnd"]
            def publish(status,**evidence):
                self._guard(db,token)
                if "title" in evidence and (_visibility(hwnd)!="foreground_visible" or not self._same(identity)):
                    raise Denied()
                self._guard(db,token)
                if send_one(dict(state=status,registration_id=registration_id,
                                 observed_at=datetime.now(timezone.utc).isoformat(),**evidence))!=1:
                    raise OSError("window_observation_first_byte_unavailable")
                return dict(state=status)
            try:
                state=_visibility(hwnd)
                if state=="foreground_visible" and not self._same(identity):
                    state="identity_changed"
                if state!="foreground_visible":
                    # 切走、关闭、隐藏或身份变化均不可自动恢复授权。
                    try:
                        return publish(state)
                    finally:
                        self.close()
                self._guard(db,token)
                title=_title(hwnd)
                state=_visibility(hwnd)
                if state=="foreground_visible" and not self._same(identity):
                    state="identity_changed"
                if state!="foreground_visible":
                    try:
                        return publish(state)
                    finally:
                        self.close()
                self._guard(db,token)
                digest=sha256(title.encode("utf-8")).hexdigest()
                if self.last==digest:
                    return dict(state="unchanged")
                status="observed" if self.last is None else "title_changed"
                result=publish(status,title=title,visibility="foreground_visible")
                self.last=digest
                return result
            except BaseException:
                self.close()
                raise

    def revoke(self,token):
        with self.lock:
            if type(token) is not str or not self.active or self.active[0]!=token:
                raise Denied()
            self.close()
            return dict(state="revoked")

    def close(self):
        with self.lock:
            self.pending=self.active=self.last=None
            if self.timer is not None:
                self.timer.cancel()
                self.timer=None
