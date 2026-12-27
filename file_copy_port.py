"""单次明确授权的本地照片/文档副本。不执行、不解析、不覆盖。"""
from contextlib import contextmanager
import hashlib
import msvcrt
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time

from project_files import approved_root, open_checked, Close, identity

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


@contextmanager
def pinned_bytes(root, name):
    h = open_checked(root / name)
    try:
        instance = identity(h)
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
        h = None
        with os.fdopen(fd, "rb") as f:
            raw = f.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("file_bound")
            yield instance, raw
    finally:
        if h is not None:
            Close(h)


def read_pinned(root, name):
    with pinned_bytes(root, name) as item:
        return item


class FileCopy:
    """宿主先选目录及两个文件名；模型不传入路径，也不能确认。"""
    def __init__(self, owner, root, source, target, current):
        self.owner, self.current = owner, current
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
            self.source_id, raw = read_pinned(self.root, self.source)
            self.guard()
            self.sha = hashlib.sha256(raw).hexdigest()
            self.size = len(raw)
            if os.path.lexists(self.root / self.target):
                raise FileExistsError("target_exists")
        finally:
            Close(h)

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
            with pinned_bytes(self.root, self.source) as (instance, raw):
                if instance != self.source_id or hashlib.sha256(raw).hexdigest() != self.sha:
                    raise PermissionError("source_changed")
                with tempfile.TemporaryDirectory(prefix="eva-copy-", dir=self.root) as folder:
                    stage = Path(folder) / "draft"
                    with stage.open("xb") as f:
                        f.write(raw)
                        f.flush()
                        os.fsync(f.fileno())
                    if hashlib.sha256(stage.read_bytes()).hexdigest() != self.sha:
                        raise OSError("copy_verify")
                    self.guard()
                    # Windows rename 不替换已有目标。已提交后不再承诺撤回。
                    stage.rename(self.root / self.target)
                _, result = read_pinned(self.root, self.target)
                if hashlib.sha256(result).hexdigest() != self.sha:
                    raise OSError("copy_result_unknown")
                return dict(state="copied", filename=self.target, sha256=self.sha, bytes=self.size, source_sha256=self.sha)
        finally:
            Close(h)
