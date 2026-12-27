from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from file_copy_picker import NativeFilePicker
from file_copy_registry import FileCopyRegistry
from local_projects import LocalProjects


class FileScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.src = base / "a" / "source.txt"
        self.dst = self.src.with_name("copy.txt")
        self.src.parent.mkdir()
        self.src.write_bytes(b"synthetic")
        (base / "b").mkdir()
        (base / "b" / "note.txt").write_bytes(b"other")
        self.store = LocalProjects(base / "registry.db")
        self.a, self.b = [self.store.register("alice", name, str(base/name)) for name in ("a", "b")]
        self.store.select("alice", self.a)
        self.other = LocalProjects(self.store.path)
        self.picker = NativeFilePicker()
        self.addCleanup(self.picker.shutdown)
        self.registry = FileCopyRegistry(self.picker, self.store, lambda _: 1)

    def request(self, action, **args):
        return self.registry.request("alice", dict(action=action, **args))

    def preview(self, **args):
        task = self.request("offer")["id"]
        self.picker.choose_local(task, self.src, self.dst.name, **args)
        return task

    def switch_back(self):
        self.other.select("alice", self.b)
        self.other.select("alice", self.a)

    def test_old_preview_cannot_revive(self):
        task = self.preview()
        self.switch_back()
        with self.assertRaises(PermissionError):
            self.picker.confirm_local(task)
        self.assertFalse(self.dst.exists())
        self.picker.confirm_local(self.preview())
        self.assertEqual(self.dst.read_bytes(), b"synthetic")

    @patch.dict(os.environ, EVA_FILE_RENAME="1")
    def test_old_undo_cannot_revive(self):
        self.picker.confirm_local(self.preview(rename_mode="rename"))
        self.assertIn("alice", self.picker.rename_receipts)
        self.switch_back()
        task = self.request("offer")["id"]
        with self.assertRaises(PermissionError):
            self.picker.choose_local(task, self.dst, self.src.name, rename_mode="undo")
        self.assertFalse(self.src.exists())
        self.assertEqual(self.dst.read_bytes(), b"synthetic")

    def cancel_at(self, after_write):
        task = self.preview()
        operation, _ = self.picker.selected[task]
        method = "confirm" if after_write else "output_bytes"
        original = getattr(operation, method)
        ready, release = Event(), Event()

        def stall(*args):
            result = original(*args)
            ready.set()
            self.assertTrue(release.wait(5))
            return result

        with patch.object(operation, method, stall), ThreadPoolExecutor(2) as pool:
            worker = pool.submit(self.picker.confirm_local, task)
            try:
                self.assertTrue(ready.wait(3))
                cancel = pool.submit(self.request, "cancel", id=task).result(2)
                self.assertEqual(cancel, {"id": task, "state": "unverified"})
            finally:
                release.set()
            with self.assertRaises(PermissionError):
                worker.result(3)
        self.assertEqual(self.request("status", id=task), cancel)
        self.assertEqual(self.dst.exists(), after_write)
        self.assertEqual(self.src.read_bytes(), b"synthetic")

    def test_cancel_during_conversion(self):
        self.cancel_at(False)

    def test_cancel_after_write_before_receipt(self):
        self.cancel_at(True)
