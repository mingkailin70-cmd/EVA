"""Browser confirmation and separately explicit native foreground gesture."""
from threading import RLock
from dataclasses import dataclass
import time
from .selected_host import SelectedDesktop
from .desktop_port import VerifyRequired
from .readback_check import ReadbackCheck
from host_run import HostRun


@dataclass(frozen=True, eq=False, repr=False)
class LocalWriteConsent:
    # Never serialized by the browser or sent to the model.
    old: str
    new: str
    commit: object
    valid: object


@dataclass(frozen=True, eq=False, repr=False)
class LocalReadObservation:
    # The value stays inside the native controller; no browser/model projection.
    text: str
    valid: object
    # Host only: user explicitly chooses to share this one selected value with EVA.
    share_with_agent: object = None


class NativePreviewHandoff:
    """One host-owned task. Browser cannot submit a HWND or native grant."""
    def __init__(self, binding, current, *, seconds=60):
        if len(binding) != 3 or type(seconds) is not int or not 1 <= seconds <= 60:
            raise ValueError('invalid_scope')
        self.binding = tuple(binding)
        self.current = current
        self.end = time.monotonic() + seconds
        self.lock = RLock()
        self.state = 'prepared'
        self.claimed = False
        self.selection = None
        self.review = None
        self.offer = None
        self.writes = 0
        self._readback = None

    def _check(self, binding):
        if tuple(binding) != self.binding or time.monotonic() >= self.end or self.current(*self.binding) is not True:
            raise PermissionError('handoff_scope_changed')

    def browser_confirm(self, binding):
        with self.lock:
            self._check(binding)
            if self.state != 'prepared':
                raise PermissionError('handoff_already_used')
            # 浏览器仅确认任务，不能授权或读取窗口。
            self.state = 'await_native'
            return {'state': self.state, 'writes': 0}

    def native_preview(self, binding, selection, *, allow_write=False):
        # 仅可信本机控制器响应用户显式前台手势，不能作为 HTTP 入参。
        with self.lock:
            self._check(binding)
            if self.state != 'await_native' or type(selection) is not SelectedDesktop or selection.binding != self.binding:
                raise PermissionError('native_grant_required')
            self.state = 'running'
            self.selection = selection

        def guard():
            with self.lock:
                self._check(binding)
                if self.state != 'running':
                    raise PermissionError('handoff_cancelled')

        try:
            selection.guard()
            if not selection.selected or selection.opened or selection.bound:
                raise PermissionError('fresh_selection_required')
            with selection.open() as desktop:
                if set(desktop.steps()) == {'desktop.inspect'}:
                    observed = selection.port.read()
                    guard()
                    if observed.get('writes') != 0 or observed.get('state') != 'read_only' or type(observed.get('text')) is not str:
                        raise PermissionError('native_read_unavailable')
                    def valid():
                        with self.lock:
                            self._check(binding)
                            if self.state != 'complete' or self.review != {'state':'read_only','writes':0}:
                                raise PermissionError('native_read_expired')
                    # No second native read, no window enumeration, no new authorization.
                    # The native controller must show the exact value and obtain a separate
                    # local confirmation before invoking this closure. Never bind to HTTP.
                    text = observed['text']
                    shared = False
                    def share_with_agent(request_binding, *, local_confirmed=False):
                        nonlocal shared
                        with self.lock:
                            self._check(request_binding)
                            valid()
                            if local_confirmed is not True or shared:
                                raise PermissionError('native_agent_share_not_confirmed_or_consumed')
                            value = text
                            if len(value) > 4096 or '\0' in value:
                                raise PermissionError('native_agent_value_out_of_scope')
                            shared = True
                            return {'state':'read_only','writes':0,
                                    'source':'explicit_native_control',
                                    'text':value}
                    result=LocalReadObservation(text,valid,share_with_agent)
                    with self.lock:
                        guard()
                        self.review={'state':'read_only','writes':0}
                        self.state='complete'
                    return result
                run = HostRun(guard, desktop=desktop)
                names = run.plan(['desktop.preview_value'])
                for name in names:
                    run.advance([name])
                review = run.host_review()['desktop.preview_value']
                if review.get('writes') != 0 or review.get('state') != 'await_user_confirmation':
                    raise PermissionError('unexpected_preview')
                review = {k: review[k] for k in ('state','writes','changed') if k in review}
                spec = None
                if allow_write and review.get('changed') is True:
                    preview = selection.port.preview_for_host()
                    if preview is None or type(preview.old) is not str or type(preview.new) is not str:
                        raise PermissionError('native_preview_unavailable')
                    check = ReadbackCheck(selection)
                    spec = (dict(selection.identity), selection.pin, selection.port.root,
                            selection.port.target, preview.old, preview.new)
            with self.lock:
                guard()
                self.review = review
                if spec is not None:
                    # Close preview port before the local user returns to review. Freshly bind at commit.
                    def valid():
                        with self.lock:
                            self._check(binding)
                            if self.state != 'await_local_write' or self.offer is not offer:
                                raise PermissionError('native_write_expired')
                    offer = LocalWriteConsent(spec[4], spec[5], lambda: self._native_write(binding, offer, spec), valid)
                    self._readback = check
                    self.offer = offer
                    self.state = 'await_local_write'
                    return offer
                self.state = 'complete'
        except BaseException:
            with self.lock:
                if self.state == 'running':
                    self.state = 'failed'
            raise
        finally:
            selection.close()
            with self.lock:
                if self.selection is selection:self.selection = None

    def _native_write(self, binding, offer, spec):
        # Only the local controller receives this one-shot object. No HTTP action can commit.
        identity, pin, root, target, old, new = spec
        with self.lock:
            self._check(binding)
            if self.state != 'await_local_write' or self.offer is not offer:
                raise PermissionError('native_write_expired')
            self.offer = None
            self.state = 'checking_write'
        selection = None
        try:
            selection = SelectedDesktop(*binding, self.current, identity['hwnd'], pin)
            with self.lock:
                self._check(binding)
                if self.state != 'checking_write':
                    raise PermissionError('native_write_cancelled')
                self.selection = selection
            selection.guard()
            if selection.identity != identity or selection.port.root != root:
                raise PermissionError('native_target_changed')
            selection.select(target, new, owned_draft=True)
            observed = selection.port.read()
            if observed.get('text') != old:
                raise PermissionError('native_value_changed')
            selection.port.preview(observed)
            fresh = selection.port.preview_for_host()
            if fresh is None or fresh.old != old or fresh.new != new:
                raise PermissionError('native_value_changed')
            with self.lock:
                self._check(binding)
                if self.state != 'checking_write':
                    raise PermissionError('native_write_cancelled')
                self.state = 'writing'
                self.writes = None  # Once submitted, cancellation may not retract a mutation.
            selection.guard()
            result = selection.port.confirm(fresh)
            if result.get('writes') != 1 or result.get('text') != new or result.get('state') != 'read_back':
                raise VerifyRequired('native_write_readback_uncertain')
            with self.lock:
                self._check(binding)
                if self.state != 'writing':
                    raise VerifyRequired('native_write_cancelled_after_submit')
                self.state = 'read_back'
                self._readback = None
                self.writes = 1
                self.review = {'state':'read_back','writes':1}
            return {'state':'read_back','writes':1}
        except BaseException:
            with self.lock:
                if self.state == 'writing' or self.writes is None:
                    self.state = 'write_uncertain'
                elif self.state != 'cancelled':
                    self.state = 'failed'
                self.review = None
            raise
        finally:
            if selection is not None:
                selection.close()
                with self.lock:
                    if self.selection is selection:self.selection = None

    def native_readback(self, binding, fresh, *, local_confirmed=False):
        # 结果未知时只允许另行授权读回。当前值相同也不能证明原写入成功。
        with self.lock:
            self._check(binding)
            if self.state != 'write_uncertain' or self._readback is None:
                raise PermissionError('no_uncertain_write')
            check, self._readback = self._readback, None
        result = check.verify(fresh, local_confirmed=local_confirmed)
        with self.lock:
            self._check(binding)
            if self.state != 'write_uncertain':
                raise PermissionError('readback_cancelled')
            return result

    def status(self, binding):
        with self.lock:
            self._check(binding)
            return {'state': self.state, 'writes': self.writes, 'review': self.review}

    def cancel(self, binding):
        with self.lock:
            if tuple(binding) != self.binding:
                raise PermissionError('handoff_scope_changed')
            selection = self.selection
            self.review = None
            self.offer = None
            self._readback = None
            self.state = 'cancelled'
            writes = self.writes
        if selection:
            selection.cancel()
        return {'state':'cancelled','writes':writes}
