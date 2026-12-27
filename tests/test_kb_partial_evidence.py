"""Partial term evidence stays host-only, incomplete, and never exportable."""
import hashlib
import json
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from tests import test_project_agent_stage as base
from goal_host import Denied
from project_agent_stage import confirm_knowledge
from project_report import TempOutput
from kb_excerpt_copy import ExcerptCopy
from tool_run import ToolRun
import project_port as pp


class PartialEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.f=base.KnowledgeStageTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.host.fence_connect=self.f.connect
        with closing(self.f.connect()) as db,db:
            db.executescript("CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER); INSERT INTO memory_acl_epoch VALUES('alice',1);")
        self.folder=self.f.root/"alice"
        self.a=self.folder/"contract.txt"
        self.b=self.folder/"notes.md"
        self.a.write_text("alpha contract\nomega same document",encoding="utf8")
        self.b.write_text("gamma project note",encoding="utf8")
        self.key=self.f.store.selected("alice")
        self.f.store.refresh("alice",self.key)
        self.summaries=[]

    def dispatch(self, stage):
        run=ToolRun(stage.steps(),stage.steps(),stage.guard)
        run.dispatch(run.plan([pp.KB_SEARCH]))
        result=run.results[pp.KB_SEARCH]
        self.summaries.append(result)
        self.assertEqual(set(result),{"matchedFiles","matchedPassages","truncated","method"})
        self.assertEqual(result["matchedFiles"],0)
        self.assertEqual(result["matchedPassages"],0)
        self.assertNotIn("alpha contract",str(result))
        self.assertNotIn("partialEvidence",str(result))

    def search(self,query,*,emit=None,export=None):
        rid=self.f.prepare(query)
        return confirm_knowledge(self.f.host,"alice",rid,20,self.dispatch,emit or self.f.emit,export=export)

    def inspect(self,body,code,state,missing,files):
        self.assertEqual(code,200)
        self.assertEqual(body["writes"],0)
        d=body["observations"][0]["data"]
        self.assertEqual(d["method"],"lexical_and")
        self.assertEqual(d["items"],[])
        self.assertEqual((d["matchedFiles"],d["matchedPassages"]),(0,0))
        c=d["coverage"]
        self.assertEqual(c["state"],state)
        self.assertEqual(c["missingTerms"],missing)
        self.assertEqual(c["termEvidence"],[])
        p=c["partialEvidence"]
        by={x["ref"]:x for x in p["items"]}
        self.assertLessEqual(len(by),6)
        self.assertEqual({x["file"] for x in by.values()},files)
        for term in p["termEvidence"]:
            self.assertEqual(len(term["refs"]),1)
            item=by[term["refs"][0]]
            self.assertIn(term["term"],item["quote"])
            source=self.folder/item["file"]
            self.assertEqual(item["content_sha256"],hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(item["quote"],source.read_text("utf8").splitlines()[item["number"]-1])
            self.assertEqual((item["start"],item["end"]),(1,len(item["quote"])))
        return p

    def test_missing_other_project_term_never_fills_or_exports(self):
        folder=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(folder.cleanup)
        dest=Path(folder.name)
        cp=ExcerptCopy(TempOutput(str(dest)))
        self.addCleanup(cp.cancel)
        body,code=self.search("alpha gamma beta",export=cp)
        p=self.inspect(body,code,"incomplete",["beta"],{self.a.name,self.b.name})
        self.assertEqual({x["term"] for x in p["termEvidence"]},{"alpha","gamma"})
        self.assertNotIn("beta unrelated evidence",json.dumps(body))
        self.assertNotIn("excerptOffer",body)
        with self.assertRaises(Denied):
            cp.preview("alice",[p["items"][0]["ref"]])
        self.assertEqual(list(dest.iterdir()),[])

    def test_same_file_separate_lines_are_not_complete_and_stale_send_denied(self):
        body,code=self.search("alpha omega")
        p=self.inspect(body,code,"no_cross_file_evidence",[],{self.a.name})
        self.assertEqual({x["number"] for x in p["items"]},{1,2})
        other=self.f.root/"other"
        other.mkdir()
        (other/"contract.txt").write_text("alpha alternate",encoding="utf8")
        key=self.f.store.register("alice","alternate",str(other))
        sent=[]
        def switch(raw,code,first):
            self.f.store.select("alice",key)
            first(lambda:sent.append(True) or 1)
        with self.assertRaises(Denied):
            self.search("alpha omega",emit=switch)
        self.assertEqual(sent,[])


if __name__=="__main__":
    unittest.main()
