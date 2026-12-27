from unittest import TestCase
from tests import test_research_desk as base

class ReselectTests(TestCase):
    def setUp(self):
        self.f=base.DeskTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.call=self.f.call
        self.rows=self.call("search",query="Python")
        self.hits=self.rows["hits"]
    def preview(self,idx):
        return self.call("select",ids=[self.hits[idx]["id"]],term="Python")
    def test_reselect_uses_same_discovery_and_invalidates_old_nonce(self):
        old=self.preview(0)
        scope=self.f.desk.jobs[self.f.key]["scope"]
        proposal=scope.proposal
        with self.assertRaises(PermissionError):self.f.desk.request("other",dict(id=self.f.key,action="reselect",nonce=old["nonce"]))
        self.assertEqual(self.call("reselect",nonce=old["nonce"]),self.rows)
        self.assertEqual(len(self.f.calls),1)
        with self.assertRaises(PermissionError):scope.confirm_sources("owner",proposal)
        for action in ("read","reselect"):
            with self.assertRaises(PermissionError):self.call(action,nonce=old["nonce"])
        new=self.preview(1)
        self.assertNotEqual(new["nonce"],old["nonce"])
        for action in ("read","reselect"):
            with self.assertRaises(PermissionError):self.call(action,nonce=old["nonce"])
        self.assertEqual(len(self.f.calls),1)
        result=self.call("read",nonce=new["nonce"])
        self.assertEqual([p["url"] for p in result["pages"]],[self.hits[1]["url"]])
        self.assertEqual(result["sources"],[])
        self.assertEqual(len(self.f.calls),2)
        with self.assertRaises(PermissionError):self.call("reselect",nonce=new["nonce"])
    def test_reselect_rejects_changed_route(self):
        old=self.preview(0);self.f.network+=1
        with self.assertRaises(OSError):self.call("reselect",nonce=old["nonce"])
        self.f.network-=1
        with self.assertRaises(PermissionError):self.call("read",nonce=old["nonce"])
        self.assertEqual(len(self.f.calls),1)
    def test_cancel_blocks_reselect(self):
        old=self.preview(0);self.call("cancel")
        with self.assertRaises(PermissionError):self.call("reselect",nonce=old["nonce"])
        self.assertEqual(len(self.f.calls),1)
    def test_expired_preview_blocks_reselect(self):
        old=self.preview(0)
        self.f.desk.jobs[self.f.key]["until"]=0
        with self.assertRaises(PermissionError):self.call("reselect",nonce=old["nonce"])
        self.assertEqual(len(self.f.calls),1)
