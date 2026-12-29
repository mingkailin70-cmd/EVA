import hashlib
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from qa import model_window as window


class Window(unittest.TestCase):
    def test_preflight_input_in_frozen_copy(self):
        with tempfile.TemporaryDirectory() as d, patch.object(window,"execute") as execute:
            source = Path(d)/"batch"
            source.write_bytes(b'{"id":"demo","turns":["a"]}')
            output = Path(d)/"receipts"
            window.run(source, hashlib.sha256(source.read_bytes()).hexdigest(), output)
            execute.assert_called_once()
            self.assertFalse(execute.call_args.args[0].exists())
            self.assertFalse(output.exists())

    def test_timeout_contains_descendants(self):
        with tempfile.TemporaryDirectory() as tmp:
            child = "import time,pathlib; pathlib.Path('ready').touch(); time.sleep(1.5); pathlib.Path('late').touch()"
            parent = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child!r}]); time.sleep(10)"
            with self.assertRaises(TimeoutError):
                window.guarded(["-c",parent],1,Path(tmp))
            self.assertTrue((Path(tmp)/"ready").exists())
            time.sleep(1.6)
            self.assertFalse((Path(tmp)/"late").exists())

    def test_queue_and_reminder_guards(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("CREATE TABLE entries(done,due);CREATE TABLE life_rules(clock,quiet);"
                         "CREATE TABLE project_index_jobs(state);")
        window.idle(db)
        for sql in ("INSERT INTO entries VALUES(0,datetime('now','+3 minutes'))",
                    "INSERT INTO life_rules VALUES(time('now','+8 hours'),0)",
                    "INSERT INTO project_index_jobs VALUES('reading')"):
            db.execute(sql)
            with self.assertRaises(RuntimeError):
                window.idle(db)
            db.rollback()

    def test_restoration_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(window,"ROOT",Path(tmp)), \
             patch.object(window,"preflight",return_value="1 2"), patch.object(window,"powershell"), \
             patch.object(window,"guarded",side_effect=TimeoutError), patch.object(window,"restore") as restore:
            (Path(tmp)/"state").mkdir()
            with self.assertRaises(TimeoutError):
                window.execute(None,None,None)
            restore.assert_called_once()

    def test_inspection_rejects_invalid_resume(self):
        with patch.object(window, "candidate") as archive, patch.object(window, "execute") as execute:
            for value in ("", "../", "HEAD", window.FROZEN[:8], "0"*len(window.FROZEN)):
                with self.assertRaises(RuntimeError):
                    window.development(value, inspect_only=True)
            archive.assert_not_called()
            execute.assert_not_called()

    def test_inspection_never_switches_model(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(window,"TREE",Path(temp)), \
             patch.object(window,"candidate"), patch.object(window.sp,"run"), \
             patch.object(window,"snapshot_summary",return_value={"finished":False}), \
             patch.object(window,"execute") as execute, patch("builtins.print"):
            revision = "1"*len(window.FROZEN)
            folder = Path(temp)/"qa"/"evidence"/"windows"/revision
            folder.mkdir(parents=True)
            (folder/"checkpoint.jsonl").touch()
            window.development(revision, inspect_only=True)
            execute.assert_not_called()
