"""Host-only Excel text readback from an explicitly approved generated copy."""
import hashlib
import io
from pathlib import Path
import zipfile

from office_preview import output_root
import project_xlsx as x


def _snapshot(root, path, suffix=".xlsx", limit=x.XLSX_LIMIT):
    if (path.parent != root or path.suffix.lower() != suffix or
            path.is_symlink() or path.is_junction() or path.resolve(strict=True) != path):
        raise PermissionError("copy_path")
    st = path.stat()
    if st.st_nlink != 1 or not 0 < st.st_size <= limit:
        raise PermissionError("copy_identity")
    identity = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    with path.open("rb") as stream:
        import os
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != identity:
            raise PermissionError("copy_changed")
        raw = stream.read(limit + 1)
    after = path.stat()
    if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != identity or len(raw) != st.st_size:
        raise PermissionError("copy_changed")
    return raw, identity


def verify_display(root, filename, sha256, sheet, cells, workbook, guard):
    """Use only an already isolated, host-owned read-only native Excel workbook."""
    if (not callable(guard) or type(filename) is not str or Path(filename).name != filename
            or type(sha256) is not str or not isinstance(cells, tuple)
            or not 1 <= len(cells) <= 16 or len(set(cells)) != len(cells)
            or any(not isinstance(c, str) or not x.CELL.fullmatch(c) for c in cells)):
        raise PermissionError("scope")

    # 宿主必须持续验证授权、专属新实例 PID/创建时刻及副本身份。
    def check():
        if guard() is not True:
            raise PermissionError("host_scope")

    check()
    root = output_root(root)
    path = root / filename
    raw, identity = _snapshot(root, path)
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise PermissionError("copy_hash")
    parsed = x.read(raw, {"name": filename, "sheet": sheet})
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if sum(bool(x.WORKSHEET.fullmatch(n)) for n in z.namelist()) != 1:
            raise PermissionError("one_sheet_required")
    if parsed["omittedFormulas"] or parsed["omittedErrors"]:
        raise PermissionError("formula_or_error")
    if not set(cells) <= {r["cell"] for r in parsed["cells"]}:
        raise PermissionError("literal_scope")

    def verify_workbook():
        check()
        if (Path(str(workbook.FullName)) != path or workbook.ReadOnly is not True
                or workbook.Application.Visible or workbook.Application.Workbooks.Count != 1
                or workbook.Worksheets.Count != 1):
            raise PermissionError("workbook_scope")
        check()

    verify_workbook()
    ws = workbook.Worksheets.Item(1)
    if ws.Name != sheet:
        raise PermissionError("sheet_scope")
    result = []
    for cell in cells:
        check()
        native = ws.Range(cell)
        if native.HasFormula is not False:
            raise PermissionError("native_formula")
        text = native.Text
        if not isinstance(text, str) or len(text.encode("utf-8")) > 4096:
            raise PermissionError("native_text")
        check()
        result.append({"cell": cell, "display_text": text})
    after, observed_identity = _snapshot(root, path)
    if observed_identity != identity or hashlib.sha256(after).hexdigest() != sha256:
        raise PermissionError("copy_changed")
    verify_workbook()
    if ws.Name != sheet:
        raise PermissionError("sheet_changed")
    check()
    return {"state": "display_observed", "writes": 0, "cells": result}
