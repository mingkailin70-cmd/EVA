import json, hashlib, tempfile, zipfile
from contextlib import closing
from pathlib import Path
from goal_host import Denied
from kb_excerpt_copy import ExcerptRegistry
from project_report_stage import ReportStage, REPORT_PREVIEW
from project_agent_stage import confirm_knowledge
from tests.test_project_followup_locations import FollowupLocations

class FollowupReport(FollowupLocations):
    def test_cited_sources_offer_only_exact_excerpt(self):
        rows=self.search()
        output=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(output.cleanup)
        registry=ExcerptRegistry(output.name)
        def read(offer):
            return confirm_knowledge(self.f.host,"alice",self.prepare(rows),20,
                self.dispatch,self.emit,infer=lambda p,q:json.dumps({"answer":"summary","sources":[1]}),export=offer)
        offer=registry.reserve("alice")
        body,code=read(offer)
        self.assertEqual(body["excerptOffer"],offer.offer_id)
        self.assertEqual(body["reply"]["sources"][0]["ref"],rows[0]["ref"])
        self.assertEqual(list(Path(output.name).iterdir()),[])
        with self.assertRaises(Denied): offer.preview("alice",[rows[1]["ref"]])
        offer=registry.reserve("alice")
        body,code=read(offer)
        stage=ReportStage(offer,"alice",[rows[0]["ref"]],lambda:True)
        stage.steps()[REPORT_PREVIEW][1]()
        preview=stage.host_review()
        self.assertEqual(list(Path(output.name).iterdir()),[])
        saved=stage.confirm("alice",preview["token"],confirmed=True)
        p=Path(output.name)/saved["filename"]
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),stage.host_receipt().report_sha256)
        with zipfile.ZipFile(p) as z:
            self.assertIsNone(z.testzip())
            xml=z.read("word/document.xml").decode()
            self.assertIn(rows[0]["quote"],xml)
            self.assertNotIn(rows[1]["quote"],xml)
            self.assertNotIn("summary",xml)
        with self.assertRaises(Denied): stage.confirm("alice",preview["token"],confirmed=True)
        print("actual citation-only DOCX",p.stat().st_size,saved["sha256"])
        offer=registry.reserve("alice")
        body,code=read(offer)
        stage=ReportStage(offer,"alice",[rows[0]["ref"]],lambda:True)
        stage.steps()[REPORT_PREVIEW][1]()
        preview=stage.host_review()
        with closing(self.f.connect()) as db, db:
            db.execute("DELETE FROM memory_access WHERE session=?",("alice",))
            db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session=?",("alice",))
        with self.assertRaises(Denied): stage.confirm("alice",preview["token"],confirmed=True)
        self.assertEqual(len(list(Path(output.name).iterdir())),1)
    def test_insufficient_no_export(self):
        rows=self.search()
        output=tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(output.cleanup)
        offer=ExcerptRegistry(output.name).reserve("alice")
        body,code=confirm_knowledge(self.f.host,"alice",self.prepare(rows),20,
            self.dispatch,self.emit,infer=lambda p,q:'{"answer":"","sources":[]}',export=offer)
        self.assertEqual(body["reply"]["state"],"insufficient")
        self.assertNotIn("excerptOffer",body)
        self.assertEqual(offer.state,"closed")
        self.assertEqual(list(Path(output.name).iterdir()),[])