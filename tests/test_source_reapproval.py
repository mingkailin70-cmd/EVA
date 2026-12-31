"""Exact source permission failures, real NTFS/SQLite job and safe user message."""
import ast
import hashlib
import json
from pathlib import Path
from contextlib import closing
import unittest
from unittest.mock import patch

from project_files import Refused
from tests import test_project_index_receipt as base


def recovery_note(reason):
    # Execute the actual pure projection without importing server/model runtime.
    path = Path(__file__).resolve().parents[1] / "server.py"
    node = next(n for n in ast.parse(path.read_text("utf8")).body
                if isinstance(n, ast.FunctionDef) and n.name == "project_recovery_note")
    scope = {}
    exec(compile(ast.Module(body=[node],type_ignores=[]), str(path), "exec"), scope)
    return scope["project_recovery_note"](reason)


class SourceReapprovalTests(unittest.TestCase):
    def setUp(self):
        self.f=base.IndexReceiptTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)

    def register_csv(self):
        source=self.f.folder/"chosen.csv"
        source.write_bytes(b"metric,value\nchosen,123\n")
        grant=dict(name=source.name,sha256=hashlib.sha256(source.read_bytes()).hexdigest())
        key=self.f.store.register("alice","source-scope",str(self.f.folder),csv_grant=grant)
        self.f.store.select("alice",key)
        return source,key

    def metadata(self,key):
        with self.f.store.lock,closing(self.f.store.connect(True)) as db:
            row=self.f.store._row(db,"alice",key)
            return (row["gen"],row["manifest"],row["record_count"])

    def failed_job(self,key):
        job,accepted=self.f.jobs.start("alice",key)
        self.assertEqual(accepted["state"],"accepted")
        self.f.jobs.run(job)
        result=self.f.jobs.status("alice",key)
        self.assertEqual(result["state"],"failed",result)
        self.assertNotIn("sourceChanges",result)
        self.assertNotIn(str(self.f.folder),json.dumps(result))
        return result

    def test_actual_csv_changed_requires_reapproval_old_index_preserved(self):
        source,key=self.register_csv()
        before=self.metadata(key)
        # Short decimal fragments can occur in unrelated random job IDs.
        source.write_bytes(b"metric,value\nprivate-fixture-row,999182736451\n")
        result=self.failed_job(key)
        self.assertEqual(result["reason"],"source_scope_reapproval")
        self.assertEqual(self.metadata(key),before)
        self.assertNotIn("private-fixture-row",json.dumps(result))
        self.assertNotIn("999182736451",json.dumps(result))
        self.assertNotIn(source.name,json.dumps(result))

    def test_unrecognized_exception_is_generic_and_never_leaked(self):
        _,key=self.register_csv()
        before=self.metadata(key)
        secret="C:\\PRIVATE\\never-leak.csv"
        with patch.object(self.f.store,"prepare_refresh",side_effect=Refused("csv_changed_reapprove:"+secret)):
            result=self.failed_job(key)
        self.assertEqual(result["reason"],"source_requires_review")
        self.assertNotIn(secret,json.dumps(result))
        self.assertNotIn("never-leak",json.dumps(result))
        self.assertEqual(self.metadata(key),before)

    def test_direct_note_csv_and_unknown_no_raw_error(self):
        for reason in ("csv_changed_reapprove","csv_missing_reapprove"):
            text=recovery_note(reason)
            self.assertIn("CSV",text)
            self.assertIn("SHA-256",text)
            self.assertIn("普通刷新不能替代批准",text)
        unknown="csv_changed_reapprove:C:\\PRIVATE\\never-leak.csv"
        note=recovery_note(unknown)
        self.assertNotIn("CSV",note)
        self.assertNotIn("never-leak",note)
        self.assertIn("暂不可用",note)
        self.assertIn("重新明确",recovery_note("pptx_changed_reapprove"))


if __name__=="__main__":
    unittest.main()
