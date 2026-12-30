"""Full hits do not hide related literal evidence in another approved version."""
import hashlib
import json
import unittest
from contextlib import closing
from tests import test_project_agent_stage as base
from goal_host import Denied
from project_agent_stage import confirm_knowledge
from tool_run import ToolRun
import project_port as pp

class RelatedEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.f=base.KnowledgeStageTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.host.fence_connect=self.f.connect
        with closing(self.f.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        folder=self.f.root/"alice"
        self.full=folder/"contract.txt"
        self.full.write_text("alpha launch confirmed",encoding="utf8")
        self.related=folder/"note.md"
        self.related.write_text("launch timing needs owner review",encoding="utf8")
        (folder/"copy.md").write_bytes(self.related.read_bytes())
        (folder/"unrelated.txt").write_text("budget review only",encoding="utf8")
        (folder/"full-copy.txt").write_bytes(self.full.read_bytes())
        self.f.store.refresh("alice",self.f.store.selected("alice"))
        self.summary=None

    def dispatch(self,stage):
        run=ToolRun(stage.steps(),stage.steps(),stage.guard)
        run.dispatch(run.plan([pp.KB_SEARCH]))
        self.summary=run.results[pp.KB_SEARCH]
        self.assertEqual(set(self.summary),{"matchedFiles","matchedPassages","truncated","method"})

    def query(self,emit=None,export=None):
        return confirm_knowledge(self.f.host,"alice",self.f.prepare("alpha launch"),
                                 20,self.dispatch,emit or self.f.emit,export=export)

    def test_full_and_related_same_authorized_version(self):
        result,code=self.query()
        self.assertEqual(code,200)
        self.assertEqual(result["writes"],0)
        data=result["observations"][0]["data"]
        self.assertTrue(all("alpha launch" in r["quote"] for r in data["items"]))
        rel=data["relatedEvidence"]
        self.assertEqual(rel["state"],"partial_terms_only_not_joined")
        self.assertEqual(rel["matchedContentVersions"],1)
        self.assertEqual(rel["shownContentVersions"],1)
        self.assertFalse(rel["truncated"])
        row,=rel["items"]
        self.assertEqual(row["quote"],self.related.read_text(encoding="utf8"))
        self.assertEqual(row["content_sha256"],hashlib.sha256(self.related.read_bytes()).hexdigest())
        self.assertEqual((row["number"],row["start"],row["end"]),(1,1,len(row["quote"])))
        self.assertEqual(rel["termEvidence"],[{"term":"launch","refs":[row["ref"]]}])
        self.assertNotIn(row["ref"],json.dumps(data["items"]))
        self.assertNotIn("beta unrelated evidence",json.dumps(result))
        self.assertNotIn("relatedEvidence",self.summary)
        self.assertNotIn(row["quote"],str(self.summary))

    def test_explicit_selected_sources_do_not_expand_scope(self):
        project=self.f.store.open_selected("alice")
        self.addCleanup(project.close)
        _,gen,catalog=self.f.store.source_catalog("alice")
        names={x["file"]:x for x in catalog["files"]}
        def chosen(*wanted):
            return project.bind_source_selection(project.ticket,{"generation":gen,"files":[
                {"fileId":names[n]["fileId"],"sha256":names[n]["sha256"]} for n in wanted]})
        narrow=project.knowledge(project.ticket,"alpha launch",chosen("contract.txt","unrelated.txt"))
        self.assertNotIn("relatedEvidence",narrow)
        with_related=project.knowledge(project.ticket,"alpha launch",chosen("contract.txt","note.md"))
        self.assertEqual([x["file"] for x in with_related["relatedEvidence"]["items"]],["note.md"])

    def test_related_not_exportable(self):
        import tempfile
        from pathlib import Path
        from kb_excerpt_copy import ExcerptCopy
        from project_report import TempOutput
        with tempfile.TemporaryDirectory(prefix="eva-report-output-") as folder:
            cp=ExcerptCopy(TempOutput(folder))
            self.addCleanup(cp.cancel)
            body,code=self.query(export=cp)
            self.assertEqual(code,200)
            row=body["observations"][0]["data"]["relatedEvidence"]["items"][0]
            with self.assertRaises(Denied):
                cp.preview("alice",[row["ref"]])
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_revoke_before_first_byte(self):
        sent=[]
        def deliver(raw,code,first):
            with self.f.host.access_change("alice",False):
                with closing(self.f.connect()) as db,db:
                    db.execute("DELETE FROM memory_access WHERE session='alice'")
            first(lambda:sent.append(True) or 1)
        with self.assertRaises(Denied):
            self.query(emit=deliver)
        self.assertEqual(sent,[])

    def test_registry_refresh_invalidates_before_delivery(self):
        sent=[]
        def deliver(raw,code,first):
            self.f.store.refresh("alice",self.f.store.selected("alice"))
            first(lambda:sent.append(True) or 1)
        with self.assertRaises(Denied):
            self.query(emit=deliver)
        self.assertEqual(sent,[])

if __name__=="__main__":
    unittest.main()
