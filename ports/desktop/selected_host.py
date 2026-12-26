"""Explicit host grant -> one UIA session. No global picker or automatic focus."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
import hashlib
import time
from . import desktop_port as native

_ROOT=Path(__file__).resolve().parent
_SHA={"desktop_port.py":"af67fc34a1a5296377fa0ae4001fe6e28de3bb966f7a4ce59dd89cb188348d68",
      "DesktopBridge.exe":"af61f06d88fce75e23548d534725ccde3eb5352a13eaafb483d123b7a8786647"}

def _need(ok, why):
    if not ok: raise PermissionError(why)

def _sha(path):
    with path.open('rb') as handle: return hashlib.file_digest(handle,'sha256').hexdigest()

def verify_native():
    for name,sha in _SHA.items():
        p=_ROOT/name
        _need(p.is_file() and p.resolve().parent==_ROOT and _sha(p)==sha,'sealed_native_changed')

@dataclass(frozen=True)
class InstallPin:
    # 仅宿主配置，路径及摘要均不能由模型或普通 HTTP 请求指定。
    path:str
    sha256:str
    def check(self, image):
        p=Path(self.path); q=Path(image)
        _need(p.is_absolute() and len(p.drive)==2 and p.drive[1]==':' and p.is_file(), 'local_install_required')
        _need(q.is_absolute() and q.resolve(strict=True)==p.resolve(strict=True), 'wrong_application')
        _need(p.name.lower() in ('notepad.exe','desktopbridge.exe') and 0<p.stat().st_size<=512*1024*1024,
              'unsupported_uia_application')
        _need(_sha(p)==self.sha256,'application_changed')

class SelectedDesktop:
    """一次任务、一处用户已选择的前台窗口。只把已确认的工具名称交给 HostRun。"""
    def __init__(self, owner,session,task,current, hwnd,pin,*,seconds=60):
        _need(all(type(x) is str and 1<=len(x)<=96 for x in (owner,session,task)) and callable(current), 'host_scope_required')
        _need(type(pin) is InstallPin and type(seconds) is int and 1<=seconds<=60,'pin_or_duration_invalid')
        self.binding=(owner,session,task);self.current=current;self.pin=pin;self.until=time.monotonic()+seconds
        self.lock=RLock();self.closed=False;self.opened=False;self.selected=False;self.bound=False;self.port=None
        self.guard();verify_native();self.identity=native.window_identity(hwnd);pin.check(self.identity['image'])
        self.port=native.DesktopPort(session,task,self.identity,seconds=seconds)
        try:self.guard()
        except BaseException:self.close();raise
    def guard(self):
        try: active=self.current(*self.binding) is True
        except Exception:active=False
        _need(not self.closed and active and time.monotonic()<self.until,'desktop_scope_expired')
        if self.port is not None:
            self.port.guard();self.pin.check(self.identity['image'])
    def controls_for_host(self):
        self.guard()
        # 仅宿主展示精确单控件标识；此处不给模型返回列表。
        return tuple(dict(c) for c in self.port.controls)
    def select(self,control_id,proposed=None,*,owned_draft=False):
        with self.lock:
            self.guard();_need(not self.selected and not self.opened,'selection_already_bound')
            self.port.select(control_id,proposed,local_draft=owned_draft);self.selected=True
    def steps(self):
        self.guard();_need(self.selected and self.opened,'desktop_not_open')
        return self.port.steps()
    @contextmanager
    def open(self):
        with self.lock:
            self.guard();_need(self.selected and not self.opened,'single_selected_session_required');self.opened=True
        try:yield self
        finally:self.close()
    def cancel(self):
        with self.lock:
            self.closed=True
            if self.port is not None:self.port.cancel()
    def close(self):
        self.cancel()
        if self.port is not None:self.port.close()

class BoundWorkbench:
    """每份宿主授权独立 Workbench 实例；不能将共享 Workbench() 配成无身份全局工厂。"""
    def __init__(self,selection):
        from workbench import Workbench
        _need(type(selection) is SelectedDesktop,'trusted_selection_required')
        with selection.lock:
            selection.guard();_need(selection.selected and not selection.bound and not selection.opened and
                native.PREVIEW in selection.port.steps(),'explicit_owned_draft_preview_required')
            selection.bound=True
        self.selection=selection;self.workbench=Workbench(desktop=selection.open)
        self.key=None;self.used=False;self.running=False;self.finished=False;self.lock=RLock()
    def request(self,owner,body,infer):
        _need(owner==self.selection.binding[0] and type(body) is dict,'owner_mismatch')
        action=body.get('action')
        if action=='prepare':
            with self.lock:
                self.selection.guard();_need(not self.used and body.get('desktop') is True,'single_desktop_job_required')
                result=self.workbench.request(owner,body,infer);self.key=result['id'];self.used=True
                return result
        with self.lock:
            _need(self.used and body.get('id')==self.key and action in ('confirm','cancel'),'desktop_ticket_mismatch')
            if action=='confirm':
                _need(not self.running and not self.finished,'desktop_ticket_consumed')
                self.selection.guard();self.running=True
            else:
                self.selection.cancel()
                self.finished=True
        try:return self.workbench.request(owner,body,infer)
        finally:
            with self.lock:
                if action=='confirm':self.running=False;self.finished=True
                if not self.running:self.selection.close()
