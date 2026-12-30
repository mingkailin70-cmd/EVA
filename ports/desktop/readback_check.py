"""Host-only readback of an uncertain native write; never retries it."""
from hashlib import sha256
from threading import Lock
from time import monotonic
from .selected_host import SelectedDesktop
from .desktop_port import READ

def digest(value):
    return sha256(value.encode("utf-8")).digest()

class ReadbackCheck:
    def __init__(self, selection):
        if type(selection) is not SelectedDesktop:
            raise PermissionError("trusted_selection_required")
        selection.guard()
        preview = selection.port.preview_for_host()
        if not selection.opened or preview is None or preview.old == preview.new:
            raise PermissionError("changed_preview_required")
        self.binding, self.current, self.until = selection.binding, selection.current, selection.until
        self.identity, self.pin = dict(selection.identity), selection.pin
        self.root, self.target = selection.port.root, selection.port.target
        self.expected = (digest(preview.old), digest(preview.new))
        self.lock, self.used = Lock(), False

    def guard(self):
        if monotonic() >= self.until or self.current(*self.binding) is not True:
            raise PermissionError("readback_scope_expired")

    def verify(self, fresh, *, local_confirmed=False):
        # 只读一次；不重试或撤销原写入。
        with self.lock:
            if self.used:
                raise PermissionError("readback_already_used")
            self.used = True
            expected, self.expected = self.expected, None
        if local_confirmed is not True or type(fresh) is not SelectedDesktop:
            raise PermissionError("fresh_local_confirmation_required")
        self.guard()
        fresh.guard()
        if (fresh.binding != self.binding or fresh.pin != self.pin or
                fresh.identity != self.identity or fresh.port.root != self.root or
                fresh.port.target != self.target or not fresh.selected or fresh.opened or
                fresh.bound or set(fresh.port.steps()) != {READ}):
            raise PermissionError("readback_target_changed")
        with fresh.open():
            observed = fresh.port.read()
            fresh.guard()
            self.guard()
            if observed.get("state") != "read_only" or observed.get("writes") != 0 or type(observed.get("text")) is not str:
                raise PermissionError("readback_unavailable")
            value = digest(observed["text"])
            match = "original" if value == expected[0] else "expected" if value == expected[1] else "different"
            return {"state":"current_value_verified", "match":match, "writes":0, "originalWriteCount":None}
