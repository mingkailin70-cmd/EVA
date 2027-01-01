"""Real exported evidence receipt, later exact-source audit without re-reading other files."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import hashlib

from goal_host import GoalHost, Denied
from local_projects import LocalProjects
import project_port as pp
from project_agent_stage import confirm_knowledge
from tool_run import ToolRun
from project_report import TempOutput
from kb_excerpt_copy import ExcerptCopy
from evidence_version_review import EvidenceVersionReview, registered_status


class EvidenceVersionTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(dir=Path(__file__).resolve().parents[1]);self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.root=root/"registered";self.root.mkdir()
        self.a=self.root/"a.txt";self.a.write_bytes(b"ALPHA planned")
        self.b=self.root/"b.txt";self.b.write_bytes(b"ALPHA confirmed")
        self.other=self.root/"other.txt";self.other.write_bytes(b"unrelated")
        def connect():
            return sqlite3.connect(root/"host.sqlite")
        self.connect=connect
        self.host=GoalHost(connect);self.host.fence_connect=connect
        self.store=LocalProjects(root/"registry.sqlite")
        with closing(connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                       INSERT INTO memory_access VALUES('alice');
                       CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER);
                       INSERT INTO memory_acl_epoch VALUES('alice',1);""")
        key=self.store.register("alice","synthetic",str(self.root));self.store.select("alice",key)
        self.host.bind_project("alice",self.store.open_selected("alice"));self.addCleanup(self.host.bind_project,"alice",None)
        self.out=TemporaryDirectory(prefix="eva-report-output-");self.addCleanup(self.out.cleanup)

    def export(self):
        offer=ExcerptCopy(TempOutput(self.out.name));self.addCleanup(offer.cancel)
        rid=self.host.prepare("alice",goal=pp.KB_GOAL,question="ALPHA",scope=pp.SCOPE)["requestId"]
        def dispatch(stage):
            run=ToolRun(stage.steps(),stage.steps(),stage.guard)
            run.dispatch(run.plan([pp.KB_SEARCH]))
        def emit(raw,code,first):
            first(lambda:1);return json.loads(raw),code
        body,_=confirm_knowledge(self.host,"alice",rid,20,dispatch,emit,export=offer)
        rows=body["observations"][0]["data"]["items"]
        self.assertEqual({i["file"] for i in rows},{"a.txt","b.txt"})
        preview=offer.preview("alice",[i["ref"] for i in rows])
        saved,receipt=offer.confirm("alice",preview["token"],return_receipt=True)
        self.assertEqual(saved["writes"],1)
        self.assertEqual(hashlib.sha256((Path(self.out.name)/saved["filename"]).read_bytes()).hexdigest(),receipt.report_sha256)
        self.assertEqual({s[0] for s in receipt.sources},{"a.txt","b.txt"})
        return receipt

    def test_real_export_then_selective_source_version_check(self):
        receipt=self.export()
        self.a.write_bytes(b"ALPHA changed")
        self.other.write_bytes(b"unrelated changed and not selected")
        review=EvidenceVersionReview(self.host,self.store,"alice",receipt);self.addCleanup(review.cancel)
        selected=review.preview()
        self.assertEqual({s["file"] for s in selected["sources"]},{"a.txt","b.txt"})
        with patch("evidence_version_review.registered_status",wraps=registered_status) as observe:
            got=review.decide(selected["nonce"],confirmed=True,send_one=lambda x:x)
            self.assertEqual(observe.call_count,1)
            self.assertEqual({r[0] for r in observe.call_args.args[1]["files"]},{"a.txt","b.txt"})
        self.assertFalse(got["allSelectedSourceBytesCurrent"])
        self.assertFalse(got["currentArtifactVerified"])
        rows={x["file"]:x for x in got["sources"]}
        self.assertEqual(rows["a.txt"]["state"],"modified")
        self.assertEqual(rows["a.txt"]["observedSha256"],hashlib.sha256(self.a.read_bytes()).hexdigest())
        self.assertEqual(rows["b.txt"]["state"],"unchanged")
        self.assertEqual(got["exportedReportSha256"],receipt.report_sha256)
        self.assertNotIn("ALPHA changed",str(got))
        self.assertNotIn("other.txt",str(got))
        with self.assertRaises(Denied):review.decide(selected["nonce"],confirmed=True,send_one=lambda x:x)
        print("actual exported document SHA",receipt.report_sha256,"targeted statuses",[(k,v["state"]) for k,v in rows.items()])

    def test_explicit_artifact_integrity(self):
        receipt=self.export()
        target=Path(self.out.name)/receipt.filename
        review=EvidenceVersionReview(self.host,self.store,"alice",receipt);self.addCleanup(review.cancel)
        preview=review.preview()
        self.assertNotIn("artifact",preview)
        self.assertFalse(review.decide(preview["nonce"],confirmed=True,send_one=lambda x:x)["currentArtifactVerified"])
        preview=review.preview(include_artifact=True)
        self.assertEqual(preview["artifact"]["filename"],target.name)
        self.assertTrue(review.decide(preview["nonce"],confirmed=True,send_one=lambda x:x)["currentArtifactVerified"])
        target.write_bytes(b"modified")
        def check():
            p=review.preview(include_artifact=True)
            return review.decide(p["nonce"],confirmed=True,send_one=lambda x:x)
        got=check()
        self.assertFalse(got["currentArtifactVerified"])
        self.assertEqual(got["artifact"]["state"],"modified")
        self.assertEqual(got["artifact"]["observedSha256"],hashlib.sha256(b"modified").hexdigest())
        self.assertTrue(got["allSelectedSourceBytesCurrent"])
        target.rename(target.with_suffix(".old"))
        target.write_bytes(b"unrelated replacement")
        got=check()
        self.assertEqual(got["artifact"]["state"],"replaced")
        self.assertIsNone(got["artifact"]["observedSha256"])
        target.unlink()
        self.assertEqual(check()["artifact"]["state"],"missing")
        preview=review.preview(include_artifact=True)
        with patch("evidence_version_review.registered_status",side_effect=AssertionError("cancel must not read")):
            self.assertEqual(review.decide(preview["nonce"],confirmed=False,send_one=lambda x:x),{"state":"dismissed"})
        print("real artifact: unchanged / modified / replaced / missing; cancelled without read")

    def test_new_consent_and_acl_and_real_registry_refresh(self):
        receipt=self.export()
        self.a.write_bytes(b"ALPHA changed")
        current=self.store.selected("alice")
        self.store.refresh("alice",current)
        review=EvidenceVersionReview(self.host,self.store,"alice",receipt);self.addCleanup(review.cancel)
        p=review.preview()
        with patch("evidence_version_review.registered_status",wraps=registered_status) as observe:
            got=review.decide(p["nonce"],confirmed=True,send_one=lambda x:x)
            self.assertNotEqual(got["currentGeneration"],receipt.generation)
            self.assertEqual([r[0] for r in observe.call_args.args[1]["files"]],["b.txt"])
        self.assertEqual({x["file"]:x["state"] for x in got["sources"]},{"a.txt":"registered_version_changed","b.txt":"unchanged"})
        p=review.preview()
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=2 WHERE session='alice'")
        with patch("evidence_version_review.registered_status",side_effect=AssertionError("must not read after revoke")):
            with self.assertRaises(Denied):review.decide(p["nonce"],confirmed=True,send_one=lambda _:self.fail("leaked"))

if __name__=="__main__":
    unittest.main(verbosity=2)
