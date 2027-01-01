import unittest
from unittest.mock import patch
import public_web as web
from chat_capabilities import PendingDrafts, checked_proposal
from chat_web_adapter import prepare_chat_web
from research_desk import ResearchDesk


class ChatWebAdapterTest(unittest.TestCase):
    def setUp(self):
        self.desk=ResearchDesk()
        self.drafts=PendingDrafts()
        self.calls=[]
        self.epoch=1
        self.enterContext(patch.object(web,"network",return_value=1))
        self.enterContext(patch.object(web,"fetch",self.fetch))

    def fetch(self,url,route,guard,events):
        guard()
        self.calls.append(url)
        html='<h2><a href="https://docs.python.org/3/library/pathlib.html">Python pathlib</a></h2>'
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
        return html

    def current(self,owner,epoch):
        return owner=="alice" and epoch==self.epoch

    def issue(self,query="Python pathlib"):
        return {"draftToken":self.drafts.issue("alice",checked_proposal({"tool":"web.search","query":query}),1),
                "query":query}

    def preview(self,payload=None):
        return prepare_chat_web(self.desk,self.drafts,"alice",1,payload or self.issue(),current=self.current)

    def search(self,p):
        return self.desk.request("alice",{"action":"search","id":p["id"],"query":p["query"]})

    def test_withdraw_uses_only_current_unexecuted_search(self):
        key = self.preview()["id"]
        with self.assertRaises(PermissionError):
            self.desk.withdraw_search("bob", key)
        self.assertEqual(self.desk.withdraw_search("alice", key), "Python pathlib")
        with self.assertRaises(PermissionError):
            self.desk.request("alice", dict(action="search", id=key, query="Python pathlib"))
        with self.assertRaises(PermissionError):
            self.desk.withdraw_search("alice", key)
        key = self.preview()["id"]
        self.epoch += 1
        with self.assertRaises(PermissionError):
            self.desk.withdraw_search("alice", key)
        self.assertEqual(self.calls, [])

    def test_exact_explicit_search_receipt(self):
        p=self.issue()
        preview=self.preview(p)
        self.assertEqual(preview["state"],"await_consent")
        self.assertFalse(self.calls)
        with self.assertRaises(PermissionError):
            self.preview(p)
        result=self.search(preview)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(result["hits"][0]["url"],"https://docs.python.org/3/library/pathlib.html")
        self.assertTrue(result["search_receipts"])
        self.assertEqual(result["sources"],[])
        self.assertEqual(result["search_receipts"][preview["query"]]["trust"],"unverified_proxy")
        self.assertEqual(result["search_receipts"][preview["query"]]["digest"],result["hits"][0]["search_sha256"])
        with self.assertRaises(PermissionError):
            self.search(preview)

    def test_stale_scope_and_cancel_without_transmission(self):
        p=self.preview()
        self.epoch=2
        with self.assertRaises(PermissionError):
            self.search(p)
        self.epoch=1
        p=self.preview()
        self.desk.request("alice",{"action":"cancel","id":p["id"]})
        with self.assertRaises(PermissionError):
            self.search(p)
        self.assertFalse(self.calls)

    def test_forgery_and_changed_scope_inflight(self):
        for field in ("url","owner","session","authorization","engine","confirm"):
            with self.assertRaises(PermissionError):
                self.preview({**self.issue(),field:"fake"})
        with self.assertRaises(PermissionError):
            self.preview({"draftToken":"bad","query":"https://example.org"})
        p=self.preview()
        with self.assertRaises(PermissionError):
            self.desk.request("bob",{"action":"search","id":p["id"],"query":p["query"]})
        with self.assertRaises(PermissionError):
            self.desk.request("alice",{"action":"search","id":p["id"],"query":"other"})
        self.assertFalse(self.calls)
        p=self.preview()
        def changed(*args):
            result=self.fetch(*args)
            self.epoch=2
            return result
        with patch.object(web,"fetch",changed):
            with self.assertRaises(PermissionError):
                self.search(p)
        self.assertEqual(len(self.calls),1)
