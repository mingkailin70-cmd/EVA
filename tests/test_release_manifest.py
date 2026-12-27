"""版本号排序、清单完整性和发布文件校验。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from hashlib import sha256

from verify_baseline import ROOT, latest_manifest, verify


class ReleaseTests(unittest.TestCase):
    def test_version_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for version in ("1.16.9", "1.16.10", "1.16.2"):
                (root / f"release-{version}.sha256").touch()
            self.assertEqual(latest_manifest(root).name, "release-1.16.10.sha256")

    def test_current_files(self):
        # 用独立样例验证读回，开发中修改产品文件不必提前重写发布清单。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "release-1.sha256"
            file = root / "sample.py"
            file.write_bytes(b"original")
            manifest.write_text(sha256(file.read_bytes()).hexdigest() + "  sample.py", "ascii")
            with patch("verify_baseline.ROOT", root):
                self.assertEqual(verify(root, manifest), (1, []))
                file.write_bytes(b"changed")
                self.assertEqual(verify(root, manifest), (1, ["sample.py"]))

    def test_truncated_or_unsafe_manifest(self):
        lines = latest_manifest(ROOT).read_text("ascii").splitlines()
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "test.sha256"
            for entries in (lines[:-1], [lines[0], lines[0]], ["0" * 64 + "  ../other"]):
                manifest.write_text(chr(10).join(entries), "ascii")
                with self.assertRaises(ValueError):
                    verify(ROOT, manifest)
