import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import origin_reader
import public_web
from origin_report import OriginReport, OriginReportStage, ORIGIN_REPORT_PREVIEW
from project_report import TempOutput, WriteUncertain
from research_desk import ResearchDesk
from source_receipt import event
from tool_run import ToolRun


class OriginReportStageTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="eva-report-output-"))
        self.root = Path(tmp)
        self.route = 1
        self.enterContext(patch.object(public_web, "network", lambda: self.route))
        self.desk = ResearchDesk()
        self.report = OriginReport(self.desk, TempOutput(tmp))
        self.task = self.desk.compare_start("alice", "Python")["id"]
        self.live = True
        self.calls = []
        def read(url, route, guard):
            guard()
            self.calls.append(url)
            body = ("<html><head><title>Test only</title></head><body>"
                    f"<p>Python synthetic observation from {url} for validation purpose.</p></body></html>")
            receipt = event(url, body.encode(), "TLSv1.3", b"synthetic-cert", 12, "article")
            receipt.update(trust="origin_tls", peer="8.8.8.8", addresses=["8.8.8.8"],
                           resolver="dns.google", redirects=0)
            return body, receipt
        self.enterContext(patch.object(origin_reader, "read", read))

    def read(self, url):
        proposal = self.desk.request("alice", dict(action="compare_prepare", id=self.task, url=url))
        self.desk.request("alice", dict(action="direct_read", id=proposal["id"], nonce=proposal["nonce"]))

    def stage(self):
        self.read("https://docs.python.org/a")
        self.read("https://developer.mozilla.org/b")
        return OriginReportStage(self.report, "alice", self.task, lambda: self.live)

    def preview(self, stage):
        run = ToolRun(stage.steps(), stage.steps(), stage.guard)
        run.dispatch(run.plan([ORIGIN_REPORT_PREVIEW]))
        self.assertEqual(run.results[ORIGIN_REPORT_PREVIEW],
            {"state":"awaiting_confirmation", "sources":2, "writes":0})
        self.assertFalse(list(self.root.iterdir()))
        self.assertNotIn("Python", str(run.results))
        return stage.host_review()

    def test_host_selects_recovery_without_reissuing_search(self):
        from host_run import HostRun
        from origin_report import plan_origin_stage
        self.task = self.desk.compare_start("alice", "Unrelatedtopic")["id"]
        self.read("https://docs.python.org/a")
        stage = plan_origin_stage(self.report, "alice", self.task, lambda: self.live)
        run = HostRun(lambda: None, stage=stage)
        self.assertEqual(run.frame()["available"], ["web.revise_query"])
        frame = run.advance(run.plan(["web.revise_query"]))
        self.assertEqual(frame["available"], [])
        self.assertTrue(run.host_review()["search_requires_confirmation"])
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(list(self.root.iterdir()))
        self.live = False
        with self.assertRaises(PermissionError):
            run.host_review()

    def test_host_selects_preview_for_matching_evidence(self):
        self.read("https://docs.python.org/a")
        self.read("https://developer.mozilla.org/b")
        stage, review = self.desk.plan_report("alice", self.task, self.report.output, lambda: self.live)
        self.assertEqual(review["writes"], 0)
        self.assertEqual(stage.host_review(), review)
        self.assertFalse(list(self.root.iterdir()))

    def test_confirmed_read_to_actual_docx(self):
        with self.assertRaises(PermissionError):
            OriginReportStage(self.report, "alice", self.task, lambda: True)
        stage = self.stage()
        preview = self.preview(stage)
        self.assertEqual(len(self.calls), 2)
        with self.assertRaises(PermissionError): stage.host_receipt()
        with self.assertRaises(PermissionError): stage.confirm("bob", preview["nonce"], confirmed=True)
        with self.assertRaises(PermissionError): stage.confirm("alice", "wrong", confirmed=True)
        result = stage.confirm("alice", preview["nonce"], confirmed=True)
        receipt = stage.host_receipt()
        actual = Path(receipt["artifact"]["path"])
        self.assertEqual(result["writes"], 1)
        self.assertEqual(hashlib.sha256(actual.read_bytes()).hexdigest(), result["sha256"])
        self.assertEqual(len(receipt["sources"]), 2)
        with zipfile.ZipFile(actual) as z:
            xml = z.read("word/document.xml").decode()
            for source in receipt["sources"]:
                self.assertIn(source["url"], xml)
                self.assertIn(source["body_sha256"], xml)
                self.assertIn(source["excerpt_sha256"][0], xml)
                self.assertIn(source["observed_at"], xml)
        with self.assertRaises(PermissionError): stage.confirm("alice", preview["nonce"], confirmed=True)
        self.assertEqual(list(self.root.iterdir()), [actual])
        self.assertEqual(len(self.calls), 2)
        print("transport simulated; real NTFS DOCX SHA", result["sha256"])

    def test_changed_sources_block_preview_and_new_nonce_preserved(self):
        stage = self.stage()
        preview = self.preview(stage)
        newer = self.report.preview("alice", "alice", self.task)
        with self.assertRaises(PermissionError): stage.host_review()
        self.assertEqual(self.desk.compares[self.task]["origin_report"][0], newer["nonce"])
        self.assertNotEqual(newer["nonce"], preview["nonce"])
        stage = OriginReportStage(self.report, "alice", self.task, lambda: True)
        self.read("https://www.w3.org/")
        with self.assertRaises(PermissionError): stage.steps()[ORIGIN_REPORT_PREVIEW][1]()
        self.assertFalse(list(self.root.iterdir()))

    def test_cancel_and_late_current_failure_and_uncertain_write(self):
        stage = self.stage()
        p = self.preview(stage)
        self.assertEqual(stage.confirm("alice", p["nonce"], confirmed=False), {"state":"cancelled","writes":0})
        with self.assertRaises(PermissionError): stage.confirm("alice", p["nonce"], confirmed=True)
        stage = OriginReportStage(self.report, "alice", self.task, lambda: True)
        p = self.preview(stage)
        checks = iter((True, False))
        stage._current = lambda: next(checks)
        with self.assertRaises(PermissionError): stage.confirm("alice", p["nonce"], confirmed=True)
        self.assertFalse(list(self.root.iterdir()))
        stage = OriginReportStage(self.report, "alice", self.task, lambda: True)
        p = self.preview(stage)
        with patch.object(self.report.output, "save_docx", side_effect=WriteUncertain("injected")):
            self.assertEqual(stage.confirm("alice", p["nonce"], confirmed=True), {"state":"unverified"})
        with self.assertRaises(PermissionError): stage.host_receipt()
        with self.assertRaises(PermissionError): stage.confirm("alice", p["nonce"], confirmed=True)
        self.assertFalse(list(self.root.iterdir()))

    def test_network_change_denies_and_cancels(self):
        stage = self.stage()
        p = self.preview(stage)
        self.route += 1
        with self.assertRaises(PermissionError): stage.confirm("alice", p["nonce"], confirmed=True)
        self.assertFalse(list(self.root.iterdir()))