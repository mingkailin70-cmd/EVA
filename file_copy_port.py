"""单次明确授权的本地照片/文档副本。不执行、不解析、不覆盖。"""
from contextlib import contextmanager, ExitStack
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
    def __init__(self, owner, root, source, target, current, *, destination=None, expected_root_ids=None, expected_source=None):
        self.owner, self.current = owner, current
        self.source_check=getattr(current,"source_check",None)
        self.root = approved_root(root)
        self.cross_directory = destination is not None
        if self.cross_directory:
            # 仅宿主确认的普通原样复制可跨目录，原编辑副本/重命名不扩大授权。
            if (type(self) is not FileCopy or type(expected_root_ids) is not tuple
                    or len(expected_root_ids)!=2 or any(type(x) is not str or
                    not re.fullmatch(r"[a-f0-9]{64}",x) for x in expected_root_ids)):
                raise PermissionError("copy_directory_scope")
            if (type(expected_source) is not tuple or len(expected_source)!=2 or any(type(x) is not str or
                    not re.fullmatch(r"[a-f0-9]{64}",x) for x in expected_source)):
                raise PermissionError("copy_source_scope")
            previous_check=self.source_check
            def verify_source(handle):
                if identity(handle)!=expected_source[0]:raise PermissionError("source_changed")
                if previous_check is not None:previous_check(handle)
            self.source_check=verify_source
            self.destination=approved_root(destination)
            if self.destination==self.root:raise PermissionError("copy_directory_scope")
        else:
            if expected_root_ids is not None or expected_source is not None:raise PermissionError("copy_directory_scope")
            self.destination=self.root
        self.source, self.target = filename(source), filename(target)
        if ((not self.cross_directory and self.source.casefold() == self.target.casefold())
                or Path(source).suffix.lower() != Path(target).suffix.lower()):
            raise ValueError("copy_name_or_type")
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(24)
        self.until = time.monotonic() + 60
        self.guard()
        with self._directories() as (h,d):
            self.root_id,self.destination_id=identity(h),identity(d)
            if self.cross_directory and (self.root_id==self.destination_id or
                    (self.root_id,self.destination_id)!=expected_root_ids):
                raise PermissionError("copy_directory_scope_changed")
            self.guard()
            self.source_id, raw = self.read_source()
            self.guard()
            self.sha = hashlib.sha256(raw).hexdigest()
            if self.cross_directory and (self.source_id,self.sha)!=expected_source:
                raise PermissionError("source_changed")
            self.size = len(raw)
            if os.path.lexists(self.destination / self.target):
                alternative = _copy_alternative(self.destination, self.source, self.target)
                self.guard()
                raise CopyNameConflict(self.target, alternative)

    @contextmanager
    def _directories(self):
        # 保留原目录与目的目录NTFS句柄，避免发布期间目录被替换。
        with ExitStack() as stack:
            h=open_checked(self.root,True);stack.callback(Close,h)
            if self.cross_directory:
                d=open_checked(self.destination,True);stack.callback(Close,d)
            else:d=h
            yield h,d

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
            result=dict(source=self.source,target=self.target,sha256=self.sha,bytes=self.size,token=self.token)
            if self.cross_directory:
                result.update(method="copy_between_directories",source_directory=str(self.root),
                              destination_directory=str(self.destination))
            return result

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
        with self._directories() as (h,d):
            if (identity(h),identity(d))!=(self.root_id,self.destination_id):
                raise PermissionError("root_changed")
            with pinned_bytes(self.root,self.source,source_check=self.source_check) as (instance,raw):
                if instance != self.source_id or hashlib.sha256(raw).hexdigest() != self.sha:
                    raise PermissionError("source_changed")
                result_body=self.output_bytes(raw)
                if type(result_body) is not bytes or len(result_body)>LIMIT:
                    raise ValueError("copy_output_bound")
                result_sha=hashlib.sha256(result_body).hexdigest()
                attempted=False
                try:
                    with staged(self.destination, result_body) as publish:
                        self.guard()
                        if self.cross_directory:
                            from native_file_rename import _same_path
                            if not _same_path(h,self.root) or not _same_path(d,self.destination):
                                raise PermissionError("copy_directory_scope_changed")
                            if os.path.lexists(self.destination/self.target):
                                raise FileExistsError("copy_target_exists")
                        attempted=True
                        expected = publish(self.destination / self.target)
                    actual,result=read_pinned(self.destination,self.target)
                    if actual!=expected or hashlib.sha256(result).hexdigest()!=result_sha:
                        raise OSError("copy_result_unknown")
                    if self.cross_directory:
                        if not _same_path(h,self.root) or not _same_path(d,self.destination):
                            raise PermissionError()
                        self.guard()
                except Exception:
                    # 跨目录发布开始后异常可能已写入；必须保留不确定状态。
                    if self.cross_directory and attempted:
                        raise OSError("copy_result_unknown") from None
                    raise
                receipt=dict(state="copied", filename=self.target, sha256=result_sha, bytes=len(result), source_sha256=self.sha)
                # 只保存本次真实原子提交的宿主实体见证，不进入公开复制回执。
                if not self.cross_directory and Path(self.target).suffix.lower() in (".txt",".docx"):
                    self.artifact_receipt=dict(root_id=self.root_id,source=self.source,source_id=self.source_id,
                        source_sha256=self.sha,target=self.target,target_id=actual,sha256=result_sha,size=len(result))
                if self.copy_undo_allowed() and os.environ.get("EVA_FILE_COPY_UNDO")=="1" and os.environ.get("EVA_FILE_RENAME")=="1":
                    receipt["local_copy_receipt"]=dict(source=self.source,target=self.target,root_id=self.destination_id,file_id=actual,sha256=result_sha,size=len(result))
                return receipt
