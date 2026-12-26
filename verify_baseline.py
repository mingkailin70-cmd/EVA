"""核对已发布基线。仅检查清单列出的产品文件，不读取个人数据。"""
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def check(root):
    entries = (ROOT / "release-1.13.1.sha256").read_text("ascii").splitlines()
    seen = set()
    errors = []
    for entry in entries:
        digest, name = entry.split("  ", 1)
        path = (root / name).resolve()
        if name in seen or not path.is_relative_to(root) or len(digest)!=64:
            raise ValueError("发布清单无效")
        seen.add(name)
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            errors.append(name)
    if len(seen)!=66:
        raise ValueError("发布清单不完整")
    return errors


if __name__ == "__main__":
    errors = check(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT)
    print("V1.13.1",66-len(errors),"/ 66",*errors)
    sys.exit(bool(errors))
