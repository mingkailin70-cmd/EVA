"""Verify report source-registration freshness with real temporary XLSX/CSV and SQLite."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import keyed_comparison_report as report
from project_report import TempOutput
from tests.test_project_keyed_compare import KeyedCompare


class ReportSourceRegistryTests(unittest.TestCase):
    def setUp(self):
        self.f = KeyedCompare()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.p = self.f.p
        root = self.f.csv.parent.parent
        second = root/"alternate"
        second.mkdir()
        (second/"test.txt").write_text("synthetic-alt-only-secret",encoding="utf-8")
        self.other = self.p.store.register("alice","alternate",str(second))
        self.temp = tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(self.temp.cleanup)
        self.output = TempOutput(self.temp.name)
        self.args = (self.p,self.p.ticket,self.f.left,self.f.right,"amount","USD")
        self.current = lambda *_:True
        self.draft = report.preview(*self.args,self.current,self.output)

    def switch_back(self):
        # 两次实际登记切换；原项目及授权文件版本未发生改变。
        self.p.store.select("alice",self.other)
        self.p.store.select("alice",self.p.key)
        self.assertTrue(self.p.store.current("alice",self.p.key,self.p.generation))

    def save(self, draft=None, approved=lambda *_:True):
        return report.save(*self.args,self.current,self.output,
                           (draft or self.draft)["binding"],approved)

    def assert_unpublished(self, exc):
        self.assertEqual(str(exc.exception),"report_source_registry_changed")
        self.assertNotIn(str(self.f.csv.parent),str(exc.exception))
        self.assertNotIn("synthetic-alt-only-secret",str(exc.exception))
        self.assertEqual(list(Path(self.temp.name).iterdir()),[])

    def test_old_preview_after_selection_aba_and_fresh_recovery(self):
        self.switch_back()
        with self.assertRaises(PermissionError) as exc:
            self.save(approved=lambda *_:self.fail("stale approval called"))
        self.assert_unpublished(exc)
        fresh = report.preview(*self.args,self.current,self.output)
        self.assertEqual(self.draft["sha256"],fresh["sha256"])
        self.assertNotEqual(self.draft["binding"],fresh["binding"])
        result = self.save(fresh)
        self.assertEqual(result["writes"],1)
        with zipfile.ZipFile(result["path"]) as doc:
            self.assertIsNone(doc.testzip())
            xml = doc.read("word/document.xml").decode("utf-8")
        self.assertNotIn("synthetic-alt-only-secret",xml)
        self.assertIn("left=0.1",xml)
        self.assertIn("delta=0.2",xml)

    def test_selection_aba_during_approval_no_write(self):
        def approved(*_):
            self.switch_back()
            return True
        with self.assertRaises(PermissionError) as exc:
            self.save(approved=approved)
        self.assert_unpublished(exc)

    def test_registry_write_fenced_until_actual_docx_readback(self):
        original = TempOutput.save_docx
        attempted = []
        def write(output,*args):
            # Independent SQLite connection simulates an external registry writer.
            with closing(sqlite3.connect(self.p.store.path,timeout=0)) as db:
                with self.assertRaises(sqlite3.OperationalError) as exc:
                    db.execute("UPDATE project_selection SET project=? WHERE owner=?",
                               (self.other,"alice"))
                self.assertIn("locked",str(exc.exception))
            attempted.append(True)
            return original(output,*args)
        with patch.object(TempOutput,"save_docx",write):
            self.assertEqual(self.save()["writes"],1)
        self.assertEqual(attempted,[True])
        self.assertTrue(self.p.store.current("alice",self.p.key,self.p.generation))


if __name__=="__main__":
    unittest.main()
