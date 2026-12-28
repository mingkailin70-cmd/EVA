"""宿主内部同目录更名适配器；无路由、无模型入口，默认关闭。"""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import msvcrt
import os
from pathlib import Path
import re

from file_copy_port import filename, LIMIT
from project_files import approved_root, open_checked, Close, Open, Final, info, identity


class RenameUnverified(OSError):
    """原生提交可能已发生；不得自动重试或回滚。"""


class _RenameInfo(c.Structure):
    _fields_ = [("replace", w.DWORD), ("root", w.HANDLE),
                ("length", w.DWORD), ("name", w.WCHAR * 1)]


class _IoStatus(c.Structure):
    _fields_ = [("status", c.c_void_p), ("information", c.c_size_t)]


_native_rename = c.WinDLL("ntdll").NtSetInformationFile
_native_rename.argtypes = [w.HANDLE, c.POINTER(_IoStatus), w.LPVOID, w.DWORD, c.c_int]
_native_rename.restype = c.c_long


def _same_path(handle, path):
    buf = c.create_unicode_buffer(32768)
    n = Final(handle, buf, len(buf), 0)
    return 0 < n < len(buf) and os.path.normcase(buf.value) == os.path.normcase("\\\\?\\" + str(path))


def _regular(handle):
    i = info(handle)
    return not i.attrs & (0x400 | 0x10) and i.links == 1


def _read_digest(f):
    f.seek(0)
    raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("rename_file_bound")
    return hashlib.sha256(raw).hexdigest(), len(raw)


def _move(handle, target):
    raw = target.encode("utf-16-le")
    buf = c.create_string_buffer(max(c.sizeof(_RenameInfo), _RenameInfo.name.offset + len(raw) + 2))
    record = _RenameInfo.from_buffer(buf)
    record.replace = 0
    # NULL + basename: 相对于源句柄原本所在的父目录，不解析目标路径。
    record.root = None
    record.length = len(raw)
    c.memmove(c.addressof(buf) + _RenameInfo.name.offset, raw, len(raw))
    result = _native_rename(handle, c.byref(_IoStatus()), buf, len(buf), 10)
    if result < 0:
        raise OSError(f"rename_refused:{result & 0xffffffff:08x}")
    if result != 0:
        raise RenameUnverified("rename_status_unknown")


def rename_verified(*, root, source, target, root_id, file_id, sha256, size, guard, source_check=None):
    """仅供已消费本机单次许可的宿主使用；guard 每次核 owner/ACL/epoch/gen/TTL。
    返回内部身份回执，撤销必须由宿主另行授权并交换两个名称，不能自动执行。
    """
    if os.environ.get("EVA_FILE_RENAME") != "1":
        raise PermissionError("rename_disabled")
    if not callable(guard):
        raise ValueError("rename_host_guard")
    if type(root) not in (str, Path, type(Path())):
        raise ValueError("rename_root")
    if not all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x)
               for x in (root_id, file_id, sha256)):
        raise ValueError("rename_identity")
    if type(size) is not int or not 0 <= size <= LIMIT:
        raise ValueError("rename_size")
    source, target = filename(source), filename(target)
    if (source.casefold() == target.casefold()
            or Path(source).suffix.lower() != Path(target).suffix.lower()
            or any(re.fullmatch(r"(?:COM|LPT)[¹²³]", x.split(".")[0].strip(), re.I)
                   for x in (source, target))):
        raise ValueError("rename_names")
    if guard() is not True:
        raise PermissionError("rename_scope")
    root = approved_root(root)
    parent = open_checked(root, True)
    handle = None
    try:
        if identity(parent) != root_id:
            raise PermissionError("rename_root_changed")
        handle = Open(str(root / source), 0x80010000, 1, None, 3, 0x02200000, None)
        if handle == c.c_void_p(-1).value:
            handle = None
            raise PermissionError("rename_open_failed")
        if not _regular(handle) or identity(handle) != file_id or not _same_path(handle, root / source):
            raise PermissionError("rename_source_changed")
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = None  # fd 负责关闭原句柄。
        with os.fdopen(fd, "rb", buffering=0) as f:
            pinned = msvcrt.get_osfhandle(f.fileno())
            if source_check is not None:source_check(pinned)
            if _read_digest(f) != (sha256, size):
                raise PermissionError("rename_content_changed")
            if os.path.lexists(root / target):
                raise FileExistsError("rename_target_exists")
            if guard() is not True or not _same_path(parent, root) or not _same_path(pinned, root / source):
                raise PermissionError("rename_scope_changed")
            # 在同一 DELETE 句柄上一次原生提交，内核拒覆盖。
            if source_check is not None:source_check(pinned)
            _move(pinned, target)
            try:
                if source_check is not None:source_check(pinned)
                if (guard() is not True or not _same_path(parent, root) or not _same_path(pinned, root / target)
                        or identity(pinned) != file_id or not _regular(pinned)
                        or _read_digest(f) != (sha256, size) or os.path.lexists(root / source)
                        or guard() is not True):
                    raise RenameUnverified("rename_readback")
                if source_check is not None:source_check(pinned)
            except Exception as e:
                raise RenameUnverified("rename_readback_unknown") from e
            return dict(state="renamed", source=source, target=target,
                        root_id=root_id, file_id=file_id, sha256=sha256, size=size)
    finally:
        if handle is not None:
            Close(handle)
        Close(parent)
