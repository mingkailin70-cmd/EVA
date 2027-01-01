"""Real isolated registry -> chat draft -> consent -> existing KB result."""
import hashlib
import unittest
from unittest.mock import patch
from chat_capabilities import PendingDrafts, checked_proposal
from chat_project_adapter import prepare_chat_project
from goal_host import Denied
from project_agent_stage import confirm_knowledge
from tests import test_project_agent_stage as fixture


class ChatProjectAdapterTest(unittest.TestCase):
    setUp = fixture.KnowledgeStageTest.setUp
    connect = fixture.KnowledgeStageTest.connect
    dispatch = fixture.KnowledgeStageTest.dispatch
    emit = fixture.KnowledgeStageTest.emit
    def issue(self, query="alpha"):
        d = PendingDrafts()
        token = d.issue("alice", checked_proposal({"tool":"project.search_passages","query":query}), 1)
        return d, {"draftToken":token,"query":query}

    def test_chat_preview_and_real_sources(self):
        drafts, payload = self.issue()
        # 预览阶段不得打开原文读取函数。
        with patch("project_agent_stage.KnowledgeStage._search", side_effect=AssertionError("early search")):
            result = prepare_chat_project(self.host,self.store,drafts,"alice",1,payload)
        self.assertEqual(result["state"],"await_consent")
        self.assertIn("alice",result["note"])
        with self.assertRaises(Denied):
            prepare_chat_project(self.host,self.store,drafts,"alice",1,payload)
        body, code = confirm_knowledge(self.host,"alice",result["requestId"],20,self.dispatch,self.emit)
        self.assertEqual(code,200)
        self.assertEqual(body["writes"],0)
        item = body["observations"][0]["data"]["items"][0]
        self.assertEqual(item["quote"],"alpha private evidence")
        self.assertEqual(item["content_sha256"],hashlib.sha256((self.root/"alice"/"contract.txt").read_bytes()).hexdigest())
        self.assertNotIn("beta",str(body))

    def test_untrusted_fields_and_stale_draft(self):
        for field in ("path","owner","projectId","scope","confirm"):
            d,p = self.issue()
            with self.assertRaises(Denied):
                prepare_chat_project(self.host,self.store,d,"alice",1,{**p,field:"bob"})
        d,p = self.issue()
        with self.assertRaises(Denied):
            prepare_chat_project(self.host,self.store,d,"bob",1,p)
        with self.assertRaises(Denied):
            prepare_chat_project(self.host,self.store,d,"alice",2,p)
        d,p = self.issue()
        with self.assertRaises(Denied):
            prepare_chat_project(self.host,self.store,d,"alice",1,{**p,"query":"beta"})
        self.assertFalse(self.host.rows)

    def test_no_current_grant_and_switch_after_preview(self):
        d,p = self.issue()
        self.host.access_pending.add("alice")
        try:
            with patch.object(self.store,"open_selected",side_effect=AssertionError("unauthorized metadata")):
                with self.assertRaises(Denied):
                    prepare_chat_project(self.host,self.store,d,"alice",1,p)
        finally:
            self.host.access_pending.remove("alice")
        d,p = self.issue()
        preview = prepare_chat_project(self.host,self.store,d,"alice",1,p)
        folder=self.root/"alternate"
        folder.mkdir()
        (folder/"contract.txt").write_text("alpha changed scope",encoding="utf8")
        self.store.select("alice",self.store.register("alice","alternate",str(folder)))
        with self.assertRaises((Denied,PermissionError)):
            confirm_knowledge(self.host,"alice",preview["requestId"],20,self.dispatch,self.emit)


if __name__ == "__main__":
    unittest.main()
