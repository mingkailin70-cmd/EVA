"""已登记目录的有界顶层文件信息；不读正文，不跟随链接。"""
import os
import stat

from project_files import approved_root, open_checked, Close, identity, Refused, info

MAX_ENTRIES = 64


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
    root = approved_root(raw_root)
    h = open_checked(root, True)
    try:
        if identity(h) != expected:
            raise Refused("root_identity_changed_reapprove")
        stamp = directory_stamp(root, expected)
        rows, omitted = [], 0
        with os.scandir(root) as entries:
            for n, entry in enumerate(entries, 1):
                if n > MAX_ENTRIES:
                    raise Refused("directory_list_bound")
                details = os.stat(entry.path, follow_symlinks=False)
                # 隐藏/系统/重解析项不显示名字；硬链接不显示。
                if (details.st_file_attributes & (0x2 | 0x4 | 0x400)
                        or any(ord(c) < 32 for c in entry.name)):
                    omitted += 1
                    continue
                if stat.S_ISDIR(details.st_mode):
                    rows.append(dict(name=entry.name,kind="directory"))
                elif stat.S_ISREG(details.st_mode) and details.st_nlink == 1:
                    rows.append(dict(name=entry.name,kind="file",bytes=details.st_size))
                else:
                    omitted += 1
        if directory_stamp(root, expected) != stamp:
            raise Refused("directory_changed")
        rows.sort(key=lambda x: x["name"].casefold())
        return dict(state="observed_directory",files=rows,omitted=omitted,writes=0),stamp
    finally:
        Close(h)
