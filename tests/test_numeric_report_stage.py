import hashlib, tempfile, zipfile, unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from project_report import TempOutput, WriteUncertain
from tests import test_chat_numeric_compare as fixtures
from contextlib import closing
from unittest.mock import patch


class NumericReportStageTest(unittest.TestCase):
    setUp=fixtures.ChatNumericCompareTest.setUp
    issue=fixtures.ChatNumericCompareTest.issue
    prepare=fixtures.ChatNumericCompareTest.prepare
    current=fixtures.ChatNumericCompareTest.current

    def start(self,fmt="docx"):
        tmp=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(tmp.cleanup)
        output=TempOutput(tmp.name)
        offer,view=self.prepare()
        self.addCleanup(offer.cancel)
        result,stage=offer.confirm("alice",view["requestId"],True,lambda r:r,
                           report_output=output,report_format=fmt)
        self.assertEqual(result["writes"],0)
        self.assertFalse(list(output.root.iterdir()))
        return stage,output

    def test_real_report_both_formats(self):
        sources={p:p.read_bytes() for p in self.csv.parent.iterdir()}
        for fmt in ("docx","xlsx"):
            stage,out=self.start(fmt)
            self.assertEqual(stage.steps()["project.comparison_report_preview"][1](),
                             {"state":"awaiting_confirmation","writes":0,"sources":2})
            d=stage.host_review()
            self.assertFalse(list(out.root.iterdir()))
            saved=stage.confirm("alice",d["binding"][-1],confirmed=True)
            receipt=stage.host_receipt()
            raw=Path(receipt["path"]).read_bytes()
            self.assertEqual(saved["sha256"],hashlib.sha256(raw).hexdigest())
            self.assertEqual(d["sha256"],receipt["report_sha256"])
            self.assertEqual(receipt["left"],self.left)
            self.assertEqual(receipt["right"],self.right)
            with zipfile.ZipFile(receipt["path"]) as z:
                self.assertIsNone(z.testzip())
                xml=z.read("word/document.xml" if fmt=="docx" else "xl/worksheets/sheet2.xml").decode()
            self.assertIn("0.2",xml)
            self.assertNotIn("SECRET",xml)
            with self.assertRaises(PermissionError):
                stage.confirm("alice",d["binding"][-1],confirmed=True)
            self.assertEqual(len(list(out.root.iterdir())),1)
            print(fmt,len(raw),saved["sha256"])
        self.assertEqual(sources,{p:p.read_bytes() for p in sources})

    def test_cancel_revoke_and_uncertain(self):
        stage,out=self.start()
        stage.build();d=stage.host_review()
        with self.assertRaises(PermissionError):
            stage.confirm("bob",d["binding"][-1],confirmed=True)
        self.assertEqual(stage.confirm("alice",d["binding"][-1],confirmed=False)["state"],"cancelled")
        self.assertFalse(list(out.root.iterdir()))
        stage,out=self.start()
        stage.build();d=stage.host_review()
        self.epoch=2
        with self.assertRaises(PermissionError):
            stage.confirm("alice",d["binding"][-1],confirmed=True)
        self.assertFalse(list(out.root.iterdir()))
        self.epoch=1
        stage,out=self.start()
        stage.build();d=stage.host_review()
        with patch.object(TempOutput,"save_docx",side_effect=WriteUncertain):
            self.assertEqual(stage.confirm("alice",d["binding"][-1],confirmed=True),{"state":"unverified"})
        with self.assertRaises(PermissionError):stage.confirm("alice",d["binding"][-1],confirmed=True)
        with self.assertRaises(PermissionError):stage.host_receipt()

    def test_registry_aba(self):
        stage,out=self.start()
        stage.build();d=stage.host_review()
        # Remove then restore exact selection in two committed transactions.
        with closing(self.store.connect()) as db,db:
            db.execute("DELETE FROM project_selection WHERE owner=?",("alice",))
        self.store.select("alice",self.p.key)
        self.assertNotEqual(stage.project.knowledge_version(),stage.offer.version)
        with self.assertRaises(PermissionError):
            stage.confirm("alice",d["binding"][-1],confirmed=True)
        self.assertFalse(list(out.root.iterdir()))
