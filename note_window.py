"""只允许向新建且内容为空的记事本投递。会话撤销不能覆盖用户修改。"""
import ctypes as c
from ctypes import wintypes as w
import os
import hashlib
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time

_lock = threading.Lock()
_pending = {}
u = c.windll.user32
callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


def _text(hwnd, method):
    buf = c.create_unicode_buffer(512)
    method(hwnd, buf, len(buf))
    return buf.value


def _pid(hwnd):
    pid = w.DWORD()
    u.GetWindowThreadProcessId(hwnd, c.byref(pid))
    return pid.value


def _windows():
    items = {}
    @callback
    def collect(hwnd, _):
        if _text(hwnd, u.GetClassNameW) == "Notepad":
            items[hwnd] = _pid(hwnd)
        return True
    u.EnumWindows(collect, 0)
    return items


def _editor(top):
    found = []
    @callback
    def child(hwnd, _):
        if _text(hwnd, u.GetClassNameW) in ("RichEditD2DPT","Edit"):
            found.append(hwnd)
        return True
    u.EnumChildWindows(top, child, 0)
    return found[0] if len(found)==1 else None


def _notepad(pid):
    kernel=c.windll.kernel32
    kernel.OpenProcess.restype=w.HANDLE
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:
        return False
    try:
        buf=c.create_unicode_buffer(1024)
        size=w.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(w.HANDLE(handle),0,buf,c.byref(size)):
            return False
        exe=Path(buf.value)
        allowed = (exe==Path(os.environ['SystemRoot'])/'System32/notepad.exe'
                   or (exe.name.lower()=='notepad.exe'
                       and exe.parent.parent.parent==Path(os.environ['ProgramFiles'])/'WindowsApps'
                       and exe.parent.parent.name.startswith('Microsoft.WindowsNotepad_')))
        times=[w.FILETIME() for _ in range(4)]
        if not allowed or not kernel.GetProcessTimes(w.HANDLE(handle),*(c.byref(t) for t in times)):
            return None
        return (str(exe), times[0].dwHighDateTime<<32|times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def _check(target):
    top, pid, edit, name, identity = target
    if (not identity or _notepad(pid)!=identity or not u.IsWindow(top) or _pid(top)!=pid or _pid(edit)!=pid
            or _editor(top)!=edit or name not in _text(top,u.GetWindowTextW)):
        raise ValueError("记事本窗口或文档已改变，停止操作。")


def _send(target, message, n=0, data=0):
    _check(target)
    out = c.c_size_t()
    if not u.SendMessageTimeoutW(target[2],message,n,data,2,2000,c.byref(out)):
        raise OSError("记事本未响应")
    return out.value


def _read(target):
    if _send(target,14)>4096:
        raise ValueError("文档已修改，停止操作。")
    buf = c.create_unicode_buffer(4098)
    _send(target,13,len(buf),buf)
    return buf.value.replace("\r\n","\n").replace("\r","\n")


def _write(target, expected, value):
    if _read(target)!=expected:
        raise ValueError("文档内容已变化，保留当前文字。")
    if not _send(target,12,0,value) or _read(target)!=value:
        raise OSError("记事本读回失败")


def deliver(owner, text):
    with _lock:
        for key,item in list(_pending.items()):
            if time.monotonic()>=item[0]:
                del _pending[key]
        if owner in _pending:
            raise ValueError("本会话已有记事本草稿，请先撤销或等待五分钟。")
        if _windows():
            raise ValueError("已有记事本窗口，为避免影响现有文档，本次不操作。")
        name = "EVA-"+secrets.token_hex(12)
        path = Path(tempfile.gettempdir())/(name+".txt")
        path.touch(exist_ok=False)
        try:
            subprocess.Popen([str(Path(os.environ["SystemRoot"])/"System32/notepad.exe"),str(path)],
                             creationflags=subprocess.CREATE_NO_WINDOW)
            for _ in range(100):
                for hwnd,pid in _windows().items():
                    if name not in _text(hwnd,u.GetWindowTextW):
                        continue
                    edit = _editor(hwnd)
                    if edit:
                        identity = _notepad(pid)
                        if not identity:
                            raise ValueError("无法核实记事本进程身份。")
                        target = hwnd,pid,edit,name,identity
                        _write(target,"",text)
                        receipt=secrets.token_urlsafe(24)
                        digest=hashlib.sha256(text.encode('utf-8')).hexdigest()
                        _pending[owner] = (time.monotonic()+300,target,digest,path,receipt)
                        return {"state":"read_back","seconds":300,"receipt":receipt,"value_sha256":digest}
                time.sleep(.08)
            raise ValueError("未找到独立的记事本编辑区。")
        except Exception:
            if path.exists() and not path.is_symlink() and path.stat().st_size==0:
                path.unlink()
            raise


def undo(owner, receipt):
    with _lock:
        item=_pending.get(owner)
        # A wrong or stale receipt must not consume a newer grant for the same owner.
        if (not item or type(receipt) is not str or not receipt.isascii()
                or not secrets.compare_digest(receipt,item[4])):
            raise ValueError("撤销凭据已失效。")
        del _pending[owner]
        if time.monotonic()>=item[0]:
            raise ValueError("撤销已失效。")
        _,target,digest,path,_=item
        if not path.is_file() or path.is_symlink() or path.stat().st_size or _send(target,184):
            raise ValueError("文件已保存或改变，不覆盖。")
        current=_read(target)
        if hashlib.sha256(current.encode('utf-8')).hexdigest()!=digest:
            raise ValueError("文档内容已变化，保留当前文字。")
        _write(target,current,"")
        # 留给用户自行关闭窗口，避免连带关闭其他标签。
        return {"state":"undone"}
