"""单次明确授权的本地照片/文档副本。不执行、不解析、不覆盖。"""
from contextlib import contextmanager
import hashlib
import msvcrt
import os
from pathlib import Path
import re
import secrets
import ctypes as ct
from ctypes import wintypes as wt
import threading
import time

from project_files import approved_root, open_checked, Close, identity, Open, api

LIMIT = 16 * 1024 * 1024
SUFFIXES = {".txt", ".md", ".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg"}


def filename(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 120
            or Path(value).name != value or not re.fullmatch(r"[\w .()-]+", value)
            or value.endswith((" ", ".")) or value.startswith(".")
            or Path(value).suffix.lower() not in SUFFIXES
            or value.split(".")[0].strip().upper() in
            {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}):
        raise ValueError("unsafe_filename")
    return value


class CopyNameConflict(FileExistsError):
    """只返回本地已授权复制的名称，不创建任何文件。"""
    def __init__(self, target, suggestion):
        super().__init__("target_exists")
        self.target, self.suggestion = target, suggestion


def _copy_alternative(root, source, target):
    # 仅探测有界的派生名称，不枚举其他文件；重新预览时仍要核验。
    stem, suffix = Path(target).stem, Path(target).suffix
    for i in range(2, 12):
        tail = f" ({i}){suffix}"
        alternative = filename(stem[:120-len(tail)].rstrip(" .") + tail)
        if alternative.casefold() != source.casefold() and not os.path.lexists(root / alternative):
            return alternative
    return None


@contextmanager
def pinned_bytes(root, name, *, source_check=None):
    h = open_checked(root / name)
    try:
        if source_check is not None:source_check(h)
        instance = identity(h)
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
        h = None
        with os.fdopen(fd, "rb") as f:
            raw = f.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("file_bound")
            if source_check is not None:source_check(msvcrt.get_osfhandle(f.fileno()))
            yield instance, raw
    finally:
        if h is not None:
            Close(h)


def read_pinned(root, name, *, source_check=None):
    with pinned_bytes(root, name, source_check=source_check) as item:
        return item


_set_info = api("SetFileInformationByHandle",wt.BOOL,wt.HANDLE,wt.DWORD,wt.LPVOID,wt.DWORD)


class Rename(ct.Structure):
    _fields_ = [("replace",wt.DWORD),("root",wt.HANDLE),("length",wt.DWORD),("name",wt.WCHAR*512)]


@contextmanager
def staged(root, raw):
    # 独占同卷临时文件，按句柄改名，避免复核后临时文件被替换。
    path = root / (".eva-" + secrets.token_hex(16) + ".tmp")
    handle = Open(str(path),0xC0010000,0,None,1,0x80,None)
    if handle == ct.c_void_p(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle,os.O_RDWR | os.O_BINARY)
    except Exception:
        Close(handle)
        raise
    with os.fdopen(fd,"w+b") as f:
        renamed = False
        def publish(target):
            nonlocal renamed
            name = str(target)
            info = Rename(0,None,len(name.encode("utf-16-le")),name)
            if not _set_info(handle,3,ct.byref(info),ct.sizeof(info)):
                raise ct.WinError(ct.get_last_error())
            renamed = True
            return identity(handle)
        try:
            f.write(raw)
            f.flush()
            os.fsync(fd)
            f.seek(0)
            if f.read()!=raw:
                raise OSError("copy_verify")
            yield publish
        finally:
            if not renamed:
                flag=wt.BOOL(1)
                if not _set_info(handle,4,ct.byref(flag),ct.sizeof(flag)):
                    raise ct.WinError(ct.get_last_error())


class FileCopy:
    """宿主先选目录及两个文件名；模型不传入路径，也不能确认。"""
    def __init__(self, owner, root, source, target, current):
        self.owner, self.current = owner, current
        self.source_check=getattr(current,"source_check",None)
        self.root = approved_root(root)
        self.source, self.target = filename(source), filename(target)
        if self.source.casefold() == self.target.casefold() or Path(source).suffix.lower() != Path(target).suffix.lower():
            raise ValueError("copy_name_or_type")
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(24)
        self.until = time.monotonic() + 60
        self.guard()
        h = open_checked(self.root, True)
        try:
            self.root_id = identity(h)
            self.source_id, raw = self.read_source()
            self.guard()
            self.sha = hashlib.sha256(raw).hexdigest()
            self.size = len(raw)
            if os.path.lexists(self.root / self.target):
                alternative = _copy_alternative(self.root, self.source, self.target)
                self.guard()
                raise CopyNameConflict(self.target, alternative)
        finally:
            Close(h)

    def read_source(self):
        # 仅本地列表选择附带校验回调；直接选择保持原有行为。
        if self.source_check is None:return read_pinned(self.root,self.source)
        return read_pinned(self.root,self.source,source_check=self.source_check)

    def guard(self):
        if time.monotonic() >= self.until or not self.current(self.owner):
            raise PermissionError("copy_scope")

    def preview(self, owner):
        with self.lock:
            if owner != self.owner or not self.token:
                raise PermissionError()
            self.guard()
            return dict(source=self.source, target=self.target, sha256=self.sha, bytes=self.size, token=self.token)

    def cancel(self, owner):
        with self.lock:
            if owner != self.owner:
                raise PermissionError()
            self.token = None

    # 仅允许已验证的副本类型产生本地撤回回执。
    def copy_undo_allowed(self):
        return type(self) is FileCopy

    def output_bytes(self, raw):
        return raw

    def confirm(self, owner, token):
        with self.lock:
            if owner != self.owner or not self.token or token != self.token:
                raise PermissionError()
            self.token = None
        self.guard()
        h = open_checked(self.root, True)
        try:
            if identity(h) != self.root_id:
                raise PermissionError("root_changed")
            with pinned_bytes(self.root,self.source,source_check=self.source_check) as (instance,raw):
                if instance != self.source_id or hashlib.sha256(raw).hexdigest() != self.sha:
                    raise PermissionError("source_changed")
                result_body=self.output_bytes(raw)
                if type(result_body) is not bytes or len(result_body)>LIMIT:
                    raise ValueError("copy_output_bound")
                result_sha=hashlib.sha256(result_body).hexdigest()
                with staged(self.root, result_body) as publish:
                    self.guard()
                    expected = publish(self.root / self.target)
                # 同内容的替换文件也不能作为本次发布的回执。
                actual, result = read_pinned(self.root, self.target)
                if actual != expected or hashlib.sha256(result).hexdigest() != result_sha:
                    raise OSError("copy_result_unknown")
                receipt=dict(state="copied", filename=self.target, sha256=result_sha, bytes=len(result), source_sha256=self.sha)
                if self.copy_undo_allowed() and os.environ.get("EVA_FILE_COPY_UNDO")=="1" and os.environ.get("EVA_FILE_RENAME")=="1":
                    receipt["local_copy_receipt"]=dict(source=self.source,target=self.target,root_id=self.root_id,file_id=actual,sha256=result_sha,size=len(result))
                return receipt
        finally:
            Close(h)
