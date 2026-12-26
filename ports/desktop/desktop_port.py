"""Host-only desktop tool port for Codex ToolRun. No desktop-wide search, clicks, keystrokes or clipboard."""
from dataclasses import dataclass
from pathlib import Path
import ctypes as c
from ctypes import wintypes as w
import json,secrets,subprocess,threading,time

HERE=Path(__file__).resolve().parent
READ='desktop.inspect'; PREVIEW='desktop.preview_value'
CATALOG={READ:{'family':'desktop','action':'read','label':'读取明确选中的非密码文本控件'},PREVIEW:{'family':'desktop','action':'preview','label':'预览修改明确选中的值；不执行'}}
class Denied(ValueError):pass
class VerifyRequired(RuntimeError):pass
k=c.WinDLL('kernel32',use_last_error=True);u=c.WinDLL('user32',use_last_error=True)
k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
k.GetProcessTimes.argtypes=[w.HANDLE,c.POINTER(w.FILETIME),c.POINTER(w.FILETIME),c.POINTER(w.FILETIME),c.POINTER(w.FILETIME)]
k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,c.POINTER(w.DWORD)]
k.CreateEventW.argtypes=[w.LPVOID,w.BOOL,w.BOOL,w.LPCWSTR];k.CreateEventW.restype=w.HANDLE
k.SetEvent.argtypes=[w.HANDLE];k.SetEvent.restype=w.BOOL
u.GetWindowThreadProcessId.argtypes=[w.HWND,c.POINTER(w.DWORD)];u.GetWindowThreadProcessId.restype=w.DWORD
u.GetForegroundWindow.restype=w.HWND

def window_identity(hwnd):
    """Only a trusted host window picker may call this; never expose it to model."""
    if type(hwnd) is not int or hwnd<=0 or u.GetForegroundWindow()!=hwnd:raise Denied('user_focus_changed')
    pid=w.DWORD();u.GetWindowThreadProcessId(hwnd,c.byref(pid));handle=k.OpenProcess(0x1000,False,pid.value)
    if not handle:raise Denied('process_unavailable')
    try:
        ts=[w.FILETIME() for _ in range(4)];buf=c.create_unicode_buffer(4096);size=w.DWORD(len(buf))
        if not k.GetProcessTimes(handle,*(c.byref(x) for x in ts)) or not k.QueryFullProcessImageNameW(handle,0,buf,c.byref(size)):raise Denied('process_identity_unavailable')
        started=(ts[0].dwHighDateTime<<32|ts[0].dwLowDateTime)+504911232000000000
        return {'hwnd':hwnd,'pid':pid.value,'started':started,'image':buf.value}
    finally:k.CloseHandle(handle)

def writable_local_app(image):
    path=Path(image);system=Path(__import__('os').environ['SystemRoot']);program=Path(__import__('os').environ['ProgramFiles'])
    return (path==HERE/'DesktopBridge.exe' or path==system/'System32'/'notepad.exe' or
            (path.name.lower()=='notepad.exe' and path.parent.parent.parent==program/'WindowsApps' and path.parent.parent.name.startswith('Microsoft.WindowsNotepad_')))

@dataclass(frozen=True,eq=False)
class Preview:
    nonce:str
    old:str
    new:str

class DesktopPort:
    def __init__(self,session,task,identity,*,seconds=60):
        if any(type(v) is not str or not 0<len(v)<=96 for v in (session,task)) or type(seconds) is not int or not 1<=seconds<=60:raise Denied('invalid_scope')
        if set(identity)!={'hwnd','pid','started','image'} or window_identity(identity['hwnd'])!=identity:raise Denied('identity_changed')
        self.session,self.task=session,task;self.identity=dict(identity);self.expires=time.monotonic()+seconds
        self.lock=threading.RLock();self.serial=threading.Lock();self.cancelled=False;self.target=None;self.pending=None;self.used=False;self.root=None;self.last_observed=None
        self.event_name='Local\\EVA-UIA-'+secrets.token_hex(24);self.event=k.CreateEventW(None,True,False,self.event_name)
        if not self.event:raise Denied('cancel_event_unavailable')
        try:
            r=self._call('register');self.root=r['root'];self.controls=tuple(dict(x) for x in r['items'])
        except BaseException:self.close();raise
    def guard(self):
        if self.cancelled or not self.event or time.monotonic()>=self.expires:raise Denied('expired_or_cancelled')
        if window_identity(self.identity['hwnd'])!=self.identity:raise Denied('identity_changed')
    def _call(self,op,**extra):
        self.guard();q=dict(self.identity,op=op,cancel=self.event_name,**extra)
        if self.root:q['root']=self.root
        try:
            p=subprocess.run([str(HERE/'DesktopBridge.exe')],input=(json.dumps(q,ensure_ascii=True)+'\n').encode(),capture_output=True,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW)
            if p.returncode or len(p.stdout)>65536:raise ValueError('invalid_uia_reply')
            r=json.loads(p.stdout.decode('utf8'))
        except (subprocess.TimeoutExpired,OSError,ValueError) as exc:
            if op=='write':raise VerifyRequired('write_state_uncertain') from None
            raise Denied('uia_unavailable') from None
        if not r.get('ok'):
            if op=='write' and r.get('writes') is None:raise VerifyRequired('write_state_uncertain')
            raise Denied(r.get('error','uia_unavailable'))
        if op!='write':self.guard()
        return r
    def select(self,control_id,proposed=None,*,local_draft=False):
        """Host only, user chooses a single registered non-password field and optional draft."""
        with self.lock:
            self.guard();m=[x for x in self.controls if x['id']==control_id]
            if self.target is not None or len(m)!=1:raise Denied('unknown_or_already_bound_target')
            if proposed is not None and (type(local_draft) is not bool or not local_draft or not writable_local_app(self.identity['image'])):raise Denied('explicit_owned_local_draft_required')
            if proposed is not None and (type(proposed) is not str or len(proposed)>1024 or '\0' in proposed or not m[0]['writable']):raise Denied('invalid_or_read_only_draft')
            self.target=control_id;self.proposed=proposed
    def read(self):
        with self.serial:
            with self.lock:self.guard();target=self.target
            if not target:raise Denied('no_selected_control')
            r=self._call('read',target=target);self.last_observed={'state':'read_only','text':r['value'],'writes':0};return self.last_observed
    def preview(self,observed):
        with self.lock:
            self.guard()
            if self.proposed is None or self.pending is not None or self.used or observed is not self.last_observed or observed.get('state')!='read_only':raise Denied('preview_not_available')
            self.pending=Preview(secrets.token_hex(24),observed['text'],self.proposed)
            # ToolRun/model sees status only. Host UI displays the actual old/new separately.
            return {'state':'await_user_confirmation','writes':0,'changed':self.pending.old!=self.pending.new}
    def steps(self):
        if self.target is None:raise Denied('no_selected_control')
        return {READ:((),self.read),**({PREVIEW:((READ,),self.preview)} if self.proposed is not None else {})}
    def preview_for_host(self):
        with self.lock:self.guard();return self.pending
    def confirm(self,preview):
        """Host invokes only after displaying old/new and obtaining explicit user confirmation."""
        with self.serial:
            with self.lock:
                self.guard()
                if self.pending is None or preview is not self.pending or self.used:raise Denied('stale_or_duplicate_confirmation')
                self.used=True;self.pending=None;target=self.target
            # One native ValuePattern call. There is no retry; focus/identity/value/cancel are rechecked inside.
            r=self._call('write',target=target,expected=preview.old,next=preview.new)
            if self.cancelled:raise VerifyRequired('user_takeover_after_possible_commit')
            return {'state':'read_back','writes':r['writes'],'text':r['value']}
    def cancel(self):
        with self.lock:
            self.cancelled=True;self.pending=None
            if self.event:k.SetEvent(self.event)
    def close(self):
        self.cancel()
        with self.serial,self.lock:
            if self.event:k.CloseHandle(self.event);self.event=None

