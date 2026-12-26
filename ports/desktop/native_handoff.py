"""Browser confirmation and separately explicit native foreground gesture."""
from threading import RLock
import time
from .selected_host import SelectedDesktop
from host_run import HostRun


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

    def native_preview(self, binding, selection):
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
                run = HostRun(guard, desktop=desktop)
                names = run.plan(['desktop.preview_value'])
                for name in names:
                    run.advance([name])
                review = run.host_review()['desktop.preview_value']
                if review.get('writes') != 0 or review.get('state') != 'await_user_confirmation':
                    raise PermissionError('unexpected_preview')
                review = {k: review[k] for k in ('state','writes','changed') if k in review}
            with self.lock:
                guard()
                self.review = review
                self.state = 'complete'
        except BaseException:
            with self.lock:
                if self.state == 'running':
                    self.state = 'failed'
            raise
        finally:
            selection.close()

    def status(self, binding):
        with self.lock:
            self._check(binding)
            return {'state': self.state, 'writes': 0, 'review': self.review}

    def cancel(self, binding):
        with self.lock:
            if tuple(binding) != self.binding:
                raise PermissionError('handoff_scope_changed')
            selection = self.selection
            self.review = None
            self.state = 'cancelled'
        if selection:
            selection.cancel()
