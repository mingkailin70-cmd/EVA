import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from project_report import TempOutput
from project_files import Refused
import keyed_comparison_report as report
from tests import test_project_keyed_compare as keyed

class JointReport(unittest.TestCase):
    def setUp(self):
        self.fixture=keyed.KeyedCompare()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.tmp=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(self.tmp.cleanup)
        self.output=TempOutput(self.tmp.name)
        f=self.fixture
        self.args=(f.p,f.p.ticket,f.left,f.right,"amount","USD")
        self.current=lambda *_:True
        self.draft=report.preview(*self.args,self.current,self.output)
        self.paths=list(f.csv.parent.iterdir())
        self.original={p:p.read_bytes() for p in self.paths}
    def save(self,approved=lambda *_:True,current=None,binding=None):
        return report.save(*self.args,current or self.current,self.output,
                           self.draft["binding"] if binding is None else binding,approved)
    def test_confirmed_word_readback(self):
        result=self.save(approved=lambda *b:b==self.draft["binding"])
        path=Path(result["path"]);actual=path.read_bytes()
        self.assertEqual(hashlib.sha256(actual).hexdigest(),result["sha256"])
        self.assertEqual(result["writes"],1)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            root=ET.fromstring(z.read("word/document.xml"))
        ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        text="\n".join("".join(p.itertext()) for p in root.findall(".//w:p",ns))
        self.assertEqual(text,self.draft["text"])
        for line in ('"A" | different | left rows [1] | right rows [2] | left=0.1 | right=0.3 | delta=0.2',
                     '"B" | equal | left rows [2] | right rows [1] | left=100 | right=100 | delta=0',
                     '"N" | different | left rows [8] | right rows [9] | left=8 | right=9 | delta=1',
                     '"D" | ambiguous_key | left rows [3, 4] | right rows [3]',
                     '"F" | not_comparable'):
            self.assertIn(line,text)
        for private in ("SECRET","OUTSIDE","9900","999998","45292","555","9999","8888"):
            # Avoid false match against random SHA by checking only the results section.
            self.assertNotIn(private,text.split("Results:")[1])
        self.assertEqual({p:p.read_bytes() for p in self.paths},self.original)
        self.assertEqual(set(self.paths),set(self.fixture.csv.parent.iterdir()))
        print("DOCX bytes",len(actual),"SHA256",result["sha256"],"report",result["report_sha256"])
    def test_no_approval_or_scope(self):
        for kw in ({"approved":lambda *_:False},{"binding":("fake",)},
                   {"current":lambda *_:False}):
            with self.assertRaises(PermissionError):self.save(**kw)
        self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
    def test_changed_source(self):
        # Active NTFS source is already held read-only after preview.
        with self.assertRaises(PermissionError):self.fixture.csv.write_bytes(b"A,500\n")
        self.fixture.p.close()
        self.fixture.csv.write_bytes(b"A,500\n")
        # Reopening uses the registered old version and must refuse, or the old ticket fails.
        fresh=self.fixture.p.store.open_selected("alice")
        self.addCleanup(fresh.close)
        self.args=(fresh,fresh.ticket,*self.args[2:])
        with self.assertRaises((PermissionError,Refused)):self.save()
        self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
    def test_revoked_during_approval(self):
        valid=[True]
        def revoke(*_):
            valid[0]=False
            return True
        with self.assertRaises(PermissionError):
            self.save(approved=revoke,current=lambda *_:valid[0])
        self.assertEqual(list(Path(self.tmp.name).iterdir()),[])

    def test_concurrent_claim_and_replay(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(2)
        approvals = []
        def attempt():
            barrier.wait(timeout=5)
            try:
                return self.save(approved=lambda *b: approvals.append(b) is None)["writes"]
            except PermissionError as error:
                self.assertEqual(str(error), "report_preview_invalid")
                return 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(lambda _: attempt(), range(2))), 1)
        self.assertEqual(approvals, [self.draft["binding"]])
        self.assertEqual(len(list(Path(self.tmp.name).glob("*.docx"))), 1)
        with self.assertRaises(PermissionError):
            self.save()

    def test_uncertain_write_requires_new_preview(self):
        from unittest.mock import patch
        from project_report import WriteUncertain
        with patch.object(TempOutput, "save_docx", side_effect=WriteUncertain):
            with self.assertRaises(WriteUncertain):
                self.save()
        with self.assertRaises(PermissionError):
            self.save()
        fresh = report.preview(*self.args, self.current, self.output)
        self.assertNotEqual(fresh["binding"], self.draft["binding"])
        self.assertEqual(self.save(binding=fresh["binding"])["writes"], 1)

    def test_expiry_during_decision(self):
        from unittest.mock import patch
        import time
        clock = [time.monotonic()]
        def confirm(*_):
            clock[0] += 61
            return True
        with patch.object(report, "time") as timer:
            timer.monotonic.side_effect = lambda: clock[0]
            with self.assertRaises(PermissionError):
                self.save(approved=confirm)
        self.assertFalse(list(Path(self.tmp.name).iterdir()))
