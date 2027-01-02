import unittest
from unittest.mock import patch
import tests.test_project_keyed_compare as fixture
from chat_capabilities import checked_proposal, PendingDrafts
from chat_numeric_compare import TOOL, prepare_chat_comparison
from project_files import Refused


class ChatNumericCompareTest(unittest.TestCase):
    def setUp(self):
        fixture.KeyedCompare.setUp(self)
        self.store=self.p.store
        self.drafts=PendingDrafts()
        self.epoch=1

    def current(self,owner,epoch):
        return owner=="alice" and self.epoch==epoch

    def issue(self):
        query="比较两份预算的金额"
        def selected(v):
            return dict(zip(("fileId","sha256","sheet","keyColumn","valueColumn","firstRow","lastRow"),v))
        return dict(draftToken=self.drafts.issue("alice",checked_proposal({"tool":TOOL,"query":query}),1),
                    query=query,left=selected(self.left),right=selected(self.right),
                    metric="金额",unit="USD",alignment="explicit_text_key")

    def prepare(self,payload=None):
        return prepare_chat_comparison(self.store,self.drafts,"alice",1,payload or self.issue(),current=self.current)

    def test_followup_uses_only_reviewed_rows(self):
        import json
        from chat_numeric_compare import ChatComparisons
        registry=ChatComparisons()
        view=registry.prepare(self.store,self.drafts,"alice",1,self.issue(),self.current)
        result=registry.decide("alice",view["requestId"],True,lambda r:r,analysis=True)
        offer=result["analysisOffer"]
        def infer(profile,data):
            self.assertEqual(set(json.loads(data)),{"question","operations"})
            self.assertNotIn(self.left[1],profile+data)
            return '{"operation":"increases"}'
        with patch("local_projects.RegisteredProject.ensure_source",side_effect=AssertionError("reread")):
            preview=registry.analysis_preview("alice",offer,"哪些项目上升了？",infer)
            args=("alice",offer,preview["nonce"],True,lambda r:r)
            receipt=registry.analysis_decision(*args)
            self.assertEqual(receipt["writes"],0)
            self.assertEqual([r["delta"] for r in receipt["rows"]["increases"] if r["key"]=="A"],["0.2"])
            with self.assertRaises(PermissionError):
                registry.analysis_decision(*args)

    def test_real_two_files_confirmation(self):
        payload=self.issue()
        # 原登记项目仅取元数据，确认前不载入源文件。
        with patch("local_projects.RegisteredProject.ensure_source",side_effect=AssertionError("early read")):
            pending,view=self.prepare(payload)
        self.addCleanup(pending.cancel)
        self.assertEqual(view["state"],"await_consent")
        self.assertEqual(view["left"]["file"],"a.csv")
        with self.assertRaises(PermissionError):
            self.prepare(payload)
        result=pending.confirm("alice",view["requestId"],True,lambda x:x)
        self.assertEqual(result["writes"],0)
        a=next(r for r in result["pairs"] if r.get("key")=="A")
        self.assertEqual((a["left"],a["right"],a["delta"]),("0.1","0.3","0.2"))
        self.assertEqual(result["leftSelection"],self.left)
        self.assertEqual(result["rightSelection"],self.right)
        self.assertNotIn("SECRET",str(result))
        with self.assertRaises(PermissionError):
            pending.confirm("alice",view["requestId"],True,lambda x:x)

    def test_forgery_cancel_and_revoke(self):
        for field in ("owner","projectId","path","confirm"):
            with self.assertRaises(PermissionError):
                self.prepare({**self.issue(),field:"bogus"})
        p=self.issue()
        p["right"]["sha256"]="0"*64
        with self.assertRaises(Refused):
            self.prepare(p)
        pending,view=self.prepare()
        self.addCleanup(pending.cancel)
        with self.assertRaises(PermissionError):
            pending.confirm("bob",view["requestId"],True,lambda x:x)
        with patch("local_projects.RegisteredProject.ensure_source",side_effect=AssertionError("early read")):
            self.assertEqual(pending.confirm("alice",view["requestId"],False,lambda x:x),{"state":"dismissed","writes":0})
        pending,view=self.prepare()
        self.addCleanup(pending.cancel)
        self.epoch=2
        with patch("local_projects.RegisteredProject.ensure_source",side_effect=AssertionError("unauthorized read")):
            with self.assertRaises(PermissionError):
                pending.confirm("alice",view["requestId"],True,lambda x:self.fail("leak"))

    def test_explicit_position_only(self):
        p=self.issue()
        p["alignment"]="explicit_position"
        for side in ("left","right"):
            p[side].pop("keyColumn")
            p[side]["lastRow"]=1
        pending,view=self.prepare(p)
        self.addCleanup(pending.cancel)
        result=pending.confirm("alice",view["requestId"],True,lambda x:x)
        self.assertEqual(result["pairs"][0]["delta"],"99.9")
        self.assertEqual(result["alignment"],"explicit_position")

    def test_source_changed(self):
        pending,view=self.prepare()
        self.addCleanup(pending.cancel)
        self.csv.write_bytes(b"A,99\n")
        with self.assertRaises((Refused,PermissionError)):
            pending.confirm("alice",view["requestId"],True,lambda x:self.fail("leak"))
