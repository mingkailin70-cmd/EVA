"""Offline installation of exactly the reviewed desktop runtime; never fetch or execute it."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import tempfile

BRIDGE = "af61f06d88fce75e23548d534725ccde3eb5352a13eaafb483d123b7a8786647"
PORT = "af67fc34a1a5296377fa0ae4001fe6e28de3bb966f7a4ce59dd89cb188348d68"
SIZE = 17920
ROOT = Path(__file__).resolve().parent


def plain(path, kind):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not kind(info.st_mode)):
        raise ValueError(f"not a plain local path: {path}")
    return info


def checked(path, expected, size=None):
    info = plain(path, stat.S_ISREG)
    if size is not None and info.st_size != size:
        raise ValueError("unexpected artifact size")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("artifact hash mismatch")
    return data


def install(source):
    if os.name != "nt":
        raise ValueError("Windows desktop package only")
    directory = ROOT / "ports" / "desktop"
    for part in (ROOT, ROOT / "ports", directory):
        plain(part, stat.S_ISDIR)
    checked(directory / "desktop_port.py", PORT)
    data = checked(Path(source), BRIDGE, SIZE)
    target = directory / "DesktopBridge.exe"
    try:
        checked(target, BRIDGE, SIZE)
    except FileNotFoundError:
        # A same-directory staging file plus Windows rename creates the final name atomically;
        # an existing destination is never replaced. No partial executable is published.
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".bridge-", delete=False) as file:
            stage = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        try:
            checked(stage, BRIDGE, SIZE)
            os.rename(stage, target)
        finally:
            stage.unlink(missing_ok=True)
        checked(target, BRIDGE, SIZE)
        return "installed"
    return "already installed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="reviewed local DesktopBridge.exe")
    print(install(parser.parse_args().source))
