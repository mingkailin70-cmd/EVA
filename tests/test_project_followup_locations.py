"""Host-backed multi-file followup with actual NTFS/SQLite receipts."""
import hashlib
import json
from contextlib import closing
from unittest import TestCase
import project_port as pp
from goal_host import Denied
from project_agent_stage import confirm_knowledge
from tool_run import ToolRun
from tests.test_project_kb_cross_doc import CrossDocumentKB

class FollowupLocations(TestCase):
    def setUp(self):
        self.f = f = CrossDocumentKB()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        f.host.fence_connect=f.connect
        with closing(f.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        self.calls=[]
        self.query="技术原型 验收清单"

    def dispatch(self,stage):
        run=ToolRun(stage.steps(),stage.steps(),stage.guard)
        run.dispatch(run.plan(list(stage.steps())))
        self.assertNotIn("合成样例",str(run.results))

    def emit(self, raw, code, first):
        first(lambda:1)
        return json.loads(raw),code

    def infer(self,prompt,raw):
        self.calls.append(json.loads(raw))
        return json.dumps({"answer":"合成样例甲、合成样例乙","sources":[1,2]})

    def search(self):
        rid=self.f.prepare(self.query)
        body,code=confirm_knowledge(self.f.host,"alice",rid,20,self.dispatch,self.emit)
        self.assertEqual(code,200)
        rows=body["observations"][0]["data"]["items"]
        self.assertEqual({r["file"] for r in rows},{"design.txt","review.docx"})
        return rows

    def prepare(self,rows):
        f=self.f
        f.host.bind_project("alice",f.store.open_selected("alice"))
        return f.host.prepare("alice",goal=pp.KB_GOAL,question=self.query,scope=pp.SCOPE,
           followup=dict(question="核对两份材料",refs=[r["ref"] for r in rows]))["requestId"]

    def follow(self,rid):
        return confirm_knowledge(self.f.host,"alice",rid,20,self.dispatch,self.emit,infer=self.infer)

    def test_cited_answer_has_exact_location_hash_and_reviewed_version(self):
        rows=self.search()
        body,code=self.follow(self.prepare(rows))
        self.assertEqual(code,200)
        self.assertEqual(body["writes"],0)
        self.assertEqual(body["reply"]["state"],"cited")
        self.assertEqual(len(body["reply"]["sources"]),2)
        self.assertNotIn("file",str(self.calls))
        for source in body["reply"]["sources"]:
            row=rows[source["number"]-1]
            self.assertEqual(source["ref"],row["ref"])
            self.assertEqual(source["file"],row["file"])
            self.assertEqual(source["file_id"],row["file_id"])
            self.assertEqual(source["content_sha256"],hashlib.sha256((self.f.root/source["file"]).read_bytes()).hexdigest())
            self.assertEqual(source["location"],dict(locator=row["locator"],number=row["number"],
                           start=row["start"],end=row["start"]+len(source["quote"])-1))
        self.assertNotIn(str(self.f.root),str(body))

    def test_update_delete_old_refs_rejected_before_inference(self):
        f=self.f
        old=self.search()
        rid=self.prepare(old)
        f.a.write_text("技术原型源文件：合成样例甲新版",encoding="utf8")
        f.store.refresh("alice",f.project)
        with self.assertRaises(Denied):
            self.follow(rid)
        self.assertEqual(self.calls,[])
        new=self.search()
        self.assertTrue(set(r["ref"] for r in old).isdisjoint(r["ref"] for r in new))
        body,code=self.follow(self.prepare(new))
        self.assertEqual(code,200)
        self.assertEqual(body["reply"]["state"],"cited")
        self.assertEqual(len(self.calls),1)
        rid=self.prepare(new)
        f.b.unlink()
        f.store.refresh("alice",f.project)
        with self.assertRaises(Denied):
            self.follow(rid)
        self.assertEqual(len(self.calls),1)
