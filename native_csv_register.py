"""可信宿主本机选择单个 CSV；默认关闭，不提供 HTTP/模型入口。"""
import hashlib
import msvcrt
import os
from pathlib import Path

from project_csv import CSV_LIMIT, grant_ok
from project_files import approved_root, open_checked, identity, Close, Refused


def register_chosen_csv(store_factory, owner, name, root, *, choose, confirm, **grants):
    """调用前宿主已明确批准目录；选择仅授权读取有界字节以显示 SHA。
    再确认单个 CSV 后，使用原有 register 和 CSV 解析器。
    """
    if os.environ.get("EVA_NATIVE_CSV_PICKER") != "1":
        raise Refused("csv_picker_disabled")
    if not callable(store_factory) or not callable(choose) or not callable(confirm) or "csv_grant" in grants or "guard" in grants:
        raise Refused("csv_picker_host_scope")
    root = approved_root(root)
    parent = open_checked(root, True)
    source = None
    try:
        root_id = identity(parent)
        selected = choose(root)
        if not selected:
            return None
        path = Path(selected)
        if (not path.is_absolute() or ".." in path.parts
                or os.path.normcase(str(path.parent)) != os.path.normcase(str(root))
                or not grant_ok(dict(name=path.name, sha256="0"*64))):
            raise Refused("csv_picker_single_registered_root")
        source = open_checked(root / path.name)
        source_id = identity(source)
        fd = msvcrt.open_osfhandle(source, os.O_RDONLY | os.O_BINARY)
        source = None  # fd 接管句柄。
        with os.fdopen(fd, "rb") as f:
            raw = f.read(CSV_LIMIT+1)
            if not 0 < len(raw) <= CSV_LIMIT:
                raise Refused("csv_picker_byte_bound")
            grant = dict(name=path.name, sha256=hashlib.sha256(raw).hexdigest())

            def guard():
                # 原来的目录/文件句柄一直保持，且每次重新核对路径身份。
                h = open_checked(root, True)
                try:
                    if identity(h) != root_id:
                        raise Refused("root_identity_changed_reapprove")
                finally:
                    Close(h)
                h = open_checked(root / path.name)
                try:
                    if identity(h) != source_id:
                        raise Refused("csv_changed_reapprove")
                finally:
                    Close(h)

            guard()
            # 不展示正文，仅文件名、大小、摘要；拒绝则无登记。
            if confirm(root, dict(grant), len(raw)) is not True:
                return None
            guard()
            return store_factory().register(owner, name, root, csv_grant=grant, guard=guard, **grants)
    finally:
        if source is not None:
            Close(source)
        Close(parent)


def native_csv_register(store_factory, owner, name, root, **grants):
    """仅用户主动运行可信登记 CLI 时启动本机文件选择器。"""
    if os.environ.get("EVA_NATIVE_CSV_PICKER") != "1":
        raise Refused("csv_picker_disabled")
    import tkinter as tk
    from tkinter import filedialog, messagebox
    app = tk.Tk()
    app.withdraw()
    try:
        def choose(directory):
            return filedialog.askopenfilename(
                parent=app, initialdir=str(directory), filetypes=[("CSV", "*.csv")],
                title="EVA：选择一个 CSV（先读取摘要，不登记）")
        def confirm(directory, grant, size):
            return messagebox.askyesno("EVA 单个 CSV 登记确认",
                f"目录：{directory}\n文件：{grant['name']}\n{size} 字节\nSHA-256：{grant['sha256']}\n"
                "在已批准的目录范围内，额外索引这一份 CSV 的字面值和行列；不执行公式、不自动导出。文件改变后需要重新批准。确认？",
                parent=app)
        return register_chosen_csv(store_factory, owner, name, root, choose=choose,
                                   confirm=confirm, **grants)
    finally:
        app.destroy()
