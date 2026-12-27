"""按最新发布清单检查产品文件，不遍历模型和个人数据目录。"""
from hashlib import sha256
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent


def latest_manifest(directory):
    # 按数字比较版本，避免把 .9 排在 .11 之后。
    manifests = {}
    for path in directory.glob("release-*.sha256"):
        match = re.fullmatch(r"release-([0-9]+(?:[.][0-9]+)+)[.]sha256", path.name)
        if match:
            manifests[tuple(map(int, match[1].split(".")))] = path
    if not manifests:
        raise ValueError("找不到发布清单")
    return manifests[max(manifests)]


def verify(root, manifest):
    root = root.resolve()
    seen = set()
    errors = []
    for line in manifest.read_text("ascii").splitlines():
        digest, name = line.split("  ", 1)
        if not name or ".." in Path(name).parts:
            raise ValueError("文件路径无效")
        path = (root / name).resolve()
        if (not re.fullmatch("[a-f0-9]{64}", digest) or path in seen
                or path == root or Path(name).anchor or not path.is_relative_to(root)
                or path.relative_to(root).parts[0].lower() in {"state", "models", "runtime"}):
            raise ValueError("发布清单无效")
        seen.add(path)
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            errors.append(name)
    # 独立核对产品文件集合，避免清单被截断后仍显示全部匹配。
    expected = {p.relative_to(ROOT) for pattern in ("*.py", "*.exe", "ports/**/*.py", "web/*")
                for p in ROOT.glob(pattern) if p.is_file() and p.name != "verify_baseline.py"}
    if not seen or {p.relative_to(root) for p in seen} != expected:
        raise ValueError("发布清单与当前产品文件集合不一致")
    return len(seen), errors


def check(root):
    return verify(root, latest_manifest(ROOT))[1]


if __name__ == "__main__":
    manifest = latest_manifest(ROOT)
    total, errors = verify(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT, manifest)
    print(manifest.name, f"{total-len(errors)}/{total}", *errors)
    sys.exit(bool(errors))
