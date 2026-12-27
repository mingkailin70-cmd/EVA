"""Native picker callbacks mocked; actual self-created NTFS/SQLite registration."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from local_projects import LocalProjects
from native_csv_register import register_chosen_csv
from project_files import Refused


class CsvPickerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="eva-native-csv-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "approved"
        self.root.mkdir()
        self.external = base / "other"
        self.external.mkdir()
        self.csv = self.root / "chosen.csv"
        self.csv.write_bytes(b"metric,value\nchosen,123\n")
        self.other = self.root / "ignored.csv"
        self.other.write_bytes(b"UNAPPROVED_SENTINEL")
        (self.external / "outside.csv").write_bytes(b"external sentinel")
        self.index = base / "index.sqlite3"
        self.factory_called = 0

    def factory(self):
        self.factory_called += 1
        return LocalProjects(str(self.index))

    def choose(self, path=None, confirm=lambda *_: True):
        return register_chosen_csv(self.factory, "alice", "synthetic", self.root,
                                   choose=lambda _: str(path) if path else None, confirm=confirm)

    def test_disabled_and_cancelled_never_register(self):
        with patch.dict(os.environ, {"EVA_NATIVE_CSV_PICKER": "0"}), self.assertRaises(Refused):
            self.choose(self.csv)
        with patch.dict(os.environ, {"EVA_NATIVE_CSV_PICKER": "1"}):
            self.assertIsNone(self.choose())
            self.assertIsNone(self.choose(self.csv, lambda *_: False))
        self.assertEqual(self.factory_called, 0)
        self.assertFalse(self.index.exists())

    def test_outside_selection_rejected_before_confirmation(self):
        with patch.dict(os.environ, {"EVA_NATIVE_CSV_PICKER": "1"}):
            with self.assertRaisesRegex(Refused, "csv_picker_single_registered_root"):
                self.choose(self.external / "outside.csv", lambda *_: self.fail("confirm called"))
        self.assertEqual(self.factory_called, 0)
        self.assertFalse(self.index.exists())

    def test_single_confirmation_and_actual_pinned_register(self):
        expected = hashlib.sha256(self.csv.read_bytes()).hexdigest()
        seen = []
        def confirm(directory, grant, size):
            self.assertEqual(self.factory_called, 0)
            self.assertEqual(directory, self.root)
            self.assertEqual(grant, dict(name=self.csv.name, sha256=expected))
            self.assertEqual(size, self.csv.stat().st_size)
            self.assertFalse(self.index.exists())
            with self.assertRaises(PermissionError):
                self.csv.write_bytes(b"mutation")
            seen.append(grant)
            return True
        with patch.dict(os.environ, {"EVA_NATIVE_CSV_PICKER": "1"}):
            key = self.choose(self.csv, confirm)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.factory_called, 1)
        store = LocalProjects(str(self.index))
        with store.lock, closing(store.connect(True)) as db:
            manifest = json.loads(store._row(db, "alice", key)["manifest"])
        self.assertEqual(manifest["csv_grant"], seen[0])
        self.assertEqual([f[0] for f in manifest["files"]], [self.csv.name])
        self.assertEqual(self.other.read_bytes(), b"UNAPPROVED_SENTINEL")
        # 文件句柄随注册结束释放；变化后的旧批准仍由原机制拒绝。
        self.csv.write_bytes(b"metric,value\nchanged,456\n")
        with self.assertRaisesRegex(Refused, "csv_changed_reapprove"):
            store.refresh("alice", key)

    def test_cli_requires_original_directory_confirmation(self):
        from register_project import main
        argv=["register_project.py", "--index", str(self.index), "--session", "alice",
              "--name", "synthetic", "--directory", str(self.root), "--choose-csv"]
        with patch.dict(os.environ, {"EVA_NATIVE_CSV_PICKER": "1"}), patch("sys.argv", argv):
            with patch("builtins.input", return_value="wrong"), patch("native_csv_register.native_csv_register") as native:
                main()
                native.assert_not_called()
            with patch("builtins.input", return_value=str(self.root)), patch("native_csv_register.native_csv_register", return_value="synthetic-key") as native:
                main()
                self.assertEqual(native.call_count, 1)
                self.assertEqual(native.call_args.args[1:4], ("alice", "synthetic", str(self.root)))
        self.assertFalse(self.index.exists())

    def test_new_register_guard_rolls_back_after_index_write(self):
        store = self.factory()
        stop = False
        original = store._write_index
        def write(*args):
            nonlocal stop
            original(*args)
            stop = True
        def guard():
            if stop:
                raise Refused("test_revoke")
        grant = dict(name=self.csv.name, sha256=hashlib.sha256(self.csv.read_bytes()).hexdigest())
        with patch.object(store, "_write_index", side_effect=write):
            with self.assertRaisesRegex(Refused, "test_revoke"):
                store.register("alice", "synthetic", self.root, csv_grant=grant, guard=guard)
        self.assertTrue(stop)
        self.assertEqual(store.list("alice")["projects"], [])


if __name__ == "__main__":
    unittest.main()

class ConfirmationTests(unittest.TestCase):
    def test_non_boolean_confirmation_is_not_approval(self):
        from unittest.mock import Mock
        factory = Mock()
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"EVA_NATIVE_CSV_PICKER": "1"}):
            source = Path(d) / "demo.csv"
            source.write_bytes(b"item,1")
            for value in ("no", 1, None):
                result = register_chosen_csv(factory, "alice", "sample", d,
                    choose=lambda _: source, confirm=lambda *_, value=value: value)
                self.assertIsNone(result)
        factory.assert_not_called()
