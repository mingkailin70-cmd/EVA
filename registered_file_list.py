"""已登记目录的有界顶层文件信息；不读正文，不跟随链接。"""
import os
import stat
import hashlib
import msvcrt
from contextlib import contextmanager, ExitStack

from project_files import approved_root, open_checked, Close, identity, Refused, info

MAX_ENTRIES = 64
MAX_FIND_ENTRIES = 256


def directory_stamp(root, expected):
    h = open_checked(root, True)
    try:
        if identity(h) != expected:
            raise Refused("root_identity_changed_reapprove")
        i = info(h)
        return (i.write.dwHighDateTime, i.write.dwLowDateTime)
    finally:
        Close(h)


def snapshot(raw_root, expected):
    return _snapshot(raw_root, expected)


def find_snapshot(raw_root, expected, query):
    # 只为本地明确查询读取匹配的文件元数据，不扩大普通目录列表。
    return _snapshot(raw_root, expected, query=query)


def _snapshot(raw_root, expected, *, query=None):
    root = approved_root(raw_root)
    h = open_checked(root, True)
    try:
        if identity(h) != expected:
            raise Refused("root_identity_changed_reapprove")
        stamp = directory_stamp(root, expected)
        rows, omitted = [], 0
        with os.scandir(root) as entries:
            for n, entry in enumerate(entries, 1):
                if n > (MAX_ENTRIES if query is None else MAX_FIND_ENTRIES):
                    raise Refused("directory_list_bound" if query is None else "directory_find_scan_bound")
                if query is not None and query not in entry.name.casefold():
                    continue
                details = os.stat(entry.path, follow_symlinks=False)
                # 隐藏/系统/重解析项不显示名字；硬链接不显示。
                if (details.st_file_attributes & (0x2 | 0x4 | 0x400)
                        or any(ord(c) < 32 for c in entry.name)):
                    omitted += 1
                    continue
                if stat.S_ISDIR(details.st_mode):
                    if query is None:
                        rows.append(dict(name=entry.name,kind="directory"))
                elif stat.S_ISREG(details.st_mode) and details.st_nlink == 1:
                    rows.append(dict(name=entry.name,kind="file",bytes=details.st_size))
                    if query is not None and len(rows) > MAX_ENTRIES:
                        raise Refused("directory_find_match_bound")
                else:
                    omitted += 1
        if directory_stamp(root, expected) != stamp:
            raise Refused("directory_changed")
        rows.sort(key=lambda x: x["name"].casefold())
        return dict(state="observed_directory",files=rows,omitted=omitted,writes=0),stamp
    finally:
        Close(h)


def path_stamp(path):
    try:
        s = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return (s.st_mode, s.st_file_attributes, s.st_nlink, s.st_dev, s.st_ino,
            s.st_size, s.st_mtime_ns, s.st_ctime_ns)


@contextmanager
def registered_status(raw_root, manifest):
    """仅读已登记原路径的安全原件摘要；不索引、不解析、不遍历新文件。"""
    from index_jobs import manifest_files
    from project_documents import TOTAL_LIMIT
    registered = manifest_files(manifest)
    root = approved_root(raw_root)
    expected = manifest["root_instance"]
    with ExitStack() as stack:
        directory = open_checked(root, True)
        stack.callback(Close, directory)
        if identity(directory) != expected:
            raise Refused("root_identity_changed_reapprove")
        stamp = directory_stamp(root, expected)
        rows, omitted, witnesses, budget = [], 0, {}, TOTAL_LIMIT
        for name, (original, old_sha) in sorted(registered.items()):
            path = root / name
            before = witnesses[path] = path_stamp(path)
            row = dict(file=name, indexedSha256=old_sha, observedSha256=None)
            if before is None:
                row["state"] = "missing"
            elif before[1] & (0x2 | 0x4 | 0x400) or not stat.S_ISREG(before[0]) or before[2] != 1:
                omitted += 1  # 隐藏、系统、链接及非普通文件不返回名称。
                continue
            else:
                try:
                    h = open_checked(path)
                except Refused:
                    row["state"] = "unavailable"
                else:
                    try:
                        if info(h).attrs & (0x2 | 0x4 | 0x400):
                            omitted += 1
                            continue
                        if identity(h) != original:
                            row["state"] = "replaced"  # 不读取新身份的内容或新摘要。
                        elif before[5] > budget:
                            row["state"] = "unavailable"
                        else:
                            fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
                            h = None
                            f = stack.enter_context(os.fdopen(fd, "rb", buffering=0))
                            raw = f.read(budget + 1)
                            budget -= len(raw)
                            if budget < 0 or len(raw) != before[5]:
                                raise Refused("source_status_read_changed")
                            observed = hashlib.sha256(raw).hexdigest()
                            row.update(state="unchanged" if observed == old_sha else "modified",
                                       observedSha256=observed)
                    finally:
                        if h is not None:
                            Close(h)
            rows.append(row)
        def current():
            # 摘要原件读句柄保持到发送首字节；其他状态在提交前复核原路径元数据。
            return (directory_stamp(root, expected) == stamp
                    and all(path_stamp(p) == old for p, old in witnesses.items()))
        if not current():
            raise Refused("directory_changed")
        yield dict(state="registered_source_status", files=rows, omitted=omitted, writes=0), current
