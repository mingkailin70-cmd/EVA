import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
import zipfile
from unittest.mock import patch

import project_port as pp
from goal_host import GoalHost, Denied
from local_projects import LocalProjects
from project_agent_stage import confirm_knowledge
from kb_excerpt_copy import ExcerptRegistry
from project_report_stage import ReportStage, REPORT_PREVIEW
from tool_run import ToolRun


class ReportStageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="eva-report-chain-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src = root / "registered"
        self.src.mkdir()
        output = tempfile.TemporaryDirectory(prefix="eva-report-output-")
        self.addCleanup(output.cleanup)
        self.out = Path(output.name)
        (self.src / "a.txt").write_text("ALPHA planned", encoding="utf8")
        (self.src / "b.txt").write_text("ALPHA confirmed", encoding="utf8")
        def connect():
            return sqlite3.connect(root / "host.sqlite")
        self.host = GoalHost(connect)
        self.host.fence_connect = connect
        self.store = LocalProjects(root / "registry.sqlite")
        with closing(connect()) as db, db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
            INSERT INTO memory_access VALUES('alice');
            CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER);
            INSERT INTO memory_acl_epoch VALUES('alice',1);""")
        key = self.store.register("alice", "synthetic", str(self.src))
        self.store.select("alice", key)
        self.host.bind_project("alice", self.store.open_selected("alice"))
        self.addCleanup(self.host.bind_project, "alice", None)
        self.registry = ExcerptRegistry(str(self.out))
        self.live = True

    def candidate(self):
        self.host.bind_project("alice", self.store.open_selected("alice"))
        offer = self.registry.reserve("alice")
        self.addCleanup(offer.cancel)
        rid = self.host.prepare("alice", goal=pp.KB_GOAL, question="ALPHA", scope=pp.SCOPE)["requestId"]
        def dispatch(stage):
            run = ToolRun(stage.steps(), stage.steps(), stage.guard)
            run.dispatch(run.plan([pp.KB_SEARCH]))
            self.assertNotIn("ALPHA planned", str(run.results))
        def emit(raw, code, first):
            first(lambda: 1)
            return json.loads(raw), code
        body, _ = confirm_knowledge(self.host, "alice", rid, 20, dispatch, emit, export=offer)
        rows = body["observations"][0]["data"]["items"]
        self.assertEqual({i["file"] for i in rows}, {"a.txt", "b.txt"})
        refs = [i["ref"] for i in rows]
        return offer, refs

    def stage(self):
        offer, refs = self.candidate()
        stage = ReportStage(offer, "alice", refs, lambda: self.live)
        self.addCleanup(stage.cancel)
        return stage

    def preview(self, stage):
        run = ToolRun(stage.steps(), stage.steps(), stage.guard)
        run.dispatch(run.plan([REPORT_PREVIEW]))
        self.assertEqual(run.results[REPORT_PREVIEW],
            {"state":"awaiting_confirmation", "sources":2, "writes":0})
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertNotIn("ALPHA", str(run.results))
        return stage.host_review()

    def test_report_write_receipt_and_readback(self):
        stage = self.stage()
        preview = self.preview(stage)
        with self.assertRaises(Denied): stage.host_receipt()
        with self.assertRaises(Denied): stage.confirm("bob", preview["token"], confirmed=True)
        with self.assertRaises(Denied): stage.confirm("alice", "wrong", confirmed=True)
        saved = stage.confirm("alice", preview["token"], confirmed=True)
        actual = self.out / saved["filename"]
        receipt = stage.host_receipt()
        self.assertEqual(hashlib.sha256(actual.read_bytes()).hexdigest(), receipt.report_sha256)
        with zipfile.ZipFile(actual) as doc:
            xml = doc.read("word/document.xml").decode()
            self.assertIn("ALPHA planned", xml)
            self.assertIn("ALPHA confirmed", xml)
        self.assertEqual(saved["writes"], 1)
        with self.assertRaises(Denied): stage.confirm("alice", preview["token"], confirmed=True)
        self.assertEqual(list(self.out.iterdir()), [actual])
        print("real NTFS DOCX saved/read SHA", receipt.report_sha256)

    def test_cancel_and_scope_change(self):
        stage = self.stage()
        preview = self.preview(stage)
        self.assertEqual(stage.confirm("alice", preview["token"], confirmed=False)["state"], "cancelled")
        with self.assertRaises(Denied): stage.confirm("alice", preview["token"], confirmed=True)
        stage = self.stage()
        preview = self.preview(stage)
        self.live = False
        with self.assertRaises(Denied): stage.confirm("alice", preview["token"], confirmed=True)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_late_cancel_before_publish(self):
        stage = self.stage()
        preview = self.preview(stage)
        checks = iter((True, False))
        stage._current = lambda: next(checks)
        with self.assertRaises(Denied): stage.confirm("alice", preview["token"], confirmed=True)
        self.assertEqual(list(self.out.iterdir()), [])
        with self.assertRaises(Denied): stage.host_receipt()

    def test_missing_or_fabricated_refs_and_uncertain_result(self):
        offer, refs = self.candidate()
        with self.assertRaises(Denied): ReportStage(object(), "alice", refs, lambda: True)
        stage = ReportStage(offer, "alice", ["fabricated"], lambda: True)
        with self.assertRaises(Denied): stage.steps()[REPORT_PREVIEW][1]()
        self.assertEqual(list(self.out.iterdir()), [])
        stage = self.stage()
        preview = self.preview(stage)
        # 只对读回故障的结果契约进行隔离注入，不称实际写入。
        with patch.object(stage._offer, "confirm", return_value={"state":"unverified"}):
            self.assertEqual(stage.confirm("alice", preview["token"], confirmed=True)["state"], "unverified")
        with self.assertRaises(Denied): stage.host_receipt()
        with self.assertRaises(Denied): stage.confirm("alice", preview["token"], confirmed=True)


if __name__ == "__main__":
    unittest.main()