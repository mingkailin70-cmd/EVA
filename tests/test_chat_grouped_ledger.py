import hashlib
import zipfile
from pathlib import Path
import unittest
from unittest.mock import patch
from tests.test_grouped_ledger import GroupedLedgerTest
from chat_capabilities import PendingDrafts, checked_proposal
from chat_numeric_compare import TOOL, prepare_chat_comparison

class ChatGroupedLedgerTest(unittest.TestCase):
    setUp=GroupedLedgerTest.setUp

    def test_explicit_sum_read_confirm_and_report(self):
        drafts=PendingDrafts()
        query="Compare grouped ledger totals"
        def selected(v):
            return dict(zip(("fileId","sha256","sheet","keyColumn","valueColumn","firstRow","lastRow"),v))
        payload=dict(draftToken=drafts.issue("alice",checked_proposal({"tool":TOOL,"query":query}),1),
                     query=query,left=selected(self.left),right=selected(self.right),
                     metric="amount",unit="USD",alignment="explicit_key_sum")
        with patch("local_projects.RegisteredProject.ensure_source",side_effect=AssertionError("early read")):
            offer,view=prepare_chat_comparison(self.p.store,drafts,"alice",1,payload,
                                                current=lambda owner,epoch:owner=="alice" and epoch==1)
        self.addCleanup(offer.cancel)
        self.assertEqual(view["alignment"],"explicit_key_sum")
        self.assertEqual(view["writes"],0)
        self.assertFalse(list(Path(self.out.name).iterdir()))
        result,stage=offer.confirm("alice",view["requestId"],True,lambda x:x,
                                   report_output=self.output,report_format="xlsx")
        self.assertEqual(result["alignment"],"explicit_key_sum")
        by={x["key"]:x for x in result["pairs"] if "key" in x}
        self.assertEqual((by["D"]["leftRows"],by["D"]["rightRows"],by["D"]["delta"]),([3,4],[2,3],"7"))
        self.assertEqual(by["F"]["state"],"not_comparable")
        self.assertNotIn("delta",by["F"])
        self.assertNotIn("999998",str(result))
        self.assertEqual(stage.build()["writes"],0)
        view=stage.host_review()
        self.assertFalse(list(Path(self.out.name).iterdir()))
        saved=stage.confirm("alice",view["binding"][-1],confirmed=True)
        receipt=stage.host_receipt()
        raw=Path(receipt["path"]).read_bytes()
        self.assertEqual(saved["sha256"],hashlib.sha256(raw).hexdigest())
        with zipfile.ZipFile(receipt["path"]) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("explicit_key_sum",z.read("xl/worksheets/sheet1.xml").decode())
            self.assertNotIn("999998",z.read("xl/worksheets/sheet2.xml").decode())
        self.assertEqual({p:p.read_bytes() for p in self.original},self.original)
        with self.assertRaises(PermissionError):
            stage.confirm("alice",view["binding"][-1],confirmed=True)
        self.assertEqual(len(list(Path(self.out.name).iterdir())),1)
        print("actual grouped chat workbook",len(raw),saved["sha256"],by["D"])