from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from xml.etree import ElementTree as ET

import public_web
from origin_report import OriginReport
from ports.web.origin_summary import ConfirmedRead
from project_report import TempOutput
from project_files import Refused
from research_desk import ResearchDesk
from source_receipt import event, digest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class OriginReportTests(unittest.TestCase):
    def setUp(self):
        system_temp = tempfile.gettempdir()
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2]))
        self.enterContext(patch.object(tempfile, "tempdir", tmp))
        self.system_temp = system_temp
        self.route = 1
        self.enterContext(patch.object(public_web, "network", lambda: self.route))
        self.root = Path(tmp)/"eva-report-output-origin"
        self.root.mkdir()
        self.desk = ResearchDesk()
        self.task = self.desk.compare_start("alice", "Python")["id"]
        self.report = OriginReport(self.desk, TempOutput(str(self.root)))
        self.c = self.desk.compares[self.task]
        self.a = self.record("https://docs.python.org/a", "a", "Python supports feature X & <example>.")
        self.b = self.record("https://developer.mozilla.org/b", "b", "Python does not support feature X.")
        self.c["records"] = [self.a, self.b]

    def record(self, url, key, text, verify=True):
        consent = ConfirmedRead("alice", "alice", self.task, key, url, "Python", verify)
        receipt = event(url, text.encode(), "TLSv1.3", b"synthetic-cert", 12, "article")
        if verify:
            receipt.update(trust="origin_tls", peer="8.8.8.8", addresses=["8.8.8.8"],
                           resolver="dns.google", redirects=0)
        p = dict(text=text, sha256=digest(text.encode()))
        source = dict(url=url, body_sha256=receipt["digest"], observed_at=receipt["observed_at"],
                      excerpt_sha256=[p["sha256"]])
        return consent, dict(status="explicit_url_observed", trust=receipt["trust"],
                             sources=[source] if verify else [],
                             pages=[dict(url=url, receipt=receipt, passages=[p])])

    def preview(self):
        return self.report.preview("alice", "alice", self.task)

    def save(self, proposal, **kw):
        return self.report.save("alice", "alice", self.task, proposal["nonce"],
                                proposal["sha256"], **kw)

    def test_system_temp_host_allocation_and_docx_readback(self):
        with patch.object(tempfile, "tempdir", self.system_temp):
            output = TempOutput.create()
            self.addCleanup(output.root.rmdir)
            self.assertEqual(output.root.parent, Path(self.system_temp))
            self.report = OriginReport(self.desk, output)
            preview = self.preview()
            self.assertFalse(list(output.root.iterdir()))
            saved = self.save(preview, host_confirmed=True)
            path = Path(saved["path"])
            self.assertEqual(path.parent, output.root)
            self.addCleanup(path.unlink)
            self.assertEqual(saved["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            with zipfile.ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                body = ET.fromstring(archive.read("word/document.xml"))[0]
                lines = ["".join(n.text or "" for n in para.iter(W+"t"))
                         for para in body.findall(W+"p")]
                self.assertEqual(lines, preview["text"].split("\n"))

    def test_real_new_docx_readback_and_conflicting_quotes(self):
        review = self.desk.compare_review("alice", self.task)
        self.assertFalse(review["claim_proven"])
        proposal = self.preview()
        self.assertEqual(proposal["writes"], 0)
        self.assertFalse(list(self.root.iterdir()))
        self.assertIn("Python supports feature X & <example>.", proposal["text"])
        self.assertIn("Python does not support feature X.", proposal["text"])
        self.assertIn("\u672a\u8bc4\u4f30", proposal["text"])
        self.assertIn("\u4e0d\u80fd\u636e\u6b64\u786e\u8ba4\u7ed3\u8bba", proposal["text"])
        for _, r in self.c["records"]:
            evidence = r["sources"][0]
            self.assertIn(evidence["url"], proposal["text"])
            self.assertIn(evidence["body_sha256"], proposal["text"])
            self.assertIn(evidence["observed_at"], proposal["text"])
        old = self.root/"keep.docx";old.write_bytes(b"existing")
        with self.assertRaises(PermissionError):
            self.save(proposal)
        saved = self.save(proposal, host_confirmed=True)
        path = Path(saved["path"])
        self.assertEqual(saved["writes"], 1)
        self.assertEqual(old.read_bytes(), b"existing")
        self.assertEqual(saved["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            body = ET.fromstring(z.read("word/document.xml"))[0]
            lines = ["".join(n.text or "" for n in x.iter(W+"t")) for x in list(body)[:-1]]
            self.assertEqual("\n".join(lines), proposal["text"])
        from docx import Document
        self.assertEqual([p.text for p in Document(path).paragraphs], proposal["text"].split("\n"))
        with self.assertRaises(PermissionError):
            self.save(proposal, host_confirmed=True)
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_distinct_publishers_not_independence_and_overlap_excluded(self):
        self.c["records"] = [self.a, self.record("https://developer.mozilla.org/b", "b",
                                               self.a[1]["pages"][0]["passages"][0]["text"])]
        proposal = self.preview()
        self.assertIn("\u4e0d\u8ba1\u4e3a\u72ec\u7acb\u5019\u9009", proposal["text"])
        self.assertIn("\u8bc1\u636e\u4e0d\u8db3", proposal["text"])

    def test_proxy_and_tampered_hash_rejected(self):
        self.c["records"] = [self.a,self.record("https://developer.mozilla.org/b", "b", "Python proxy", False)]
        with self.assertRaises(PermissionError):
            self.preview()
        self.c["records"] = [self.a,deepcopy(self.b)]
        self.c["records"][1][1]["pages"][0]["passages"][0]["text"] = "Python tampered"
        with self.assertRaises(ValueError):
            self.preview()
        self.assertFalse(list(self.root.iterdir()))

    def test_expired_and_revoked_and_changed_network(self):
        p = self.preview()
        observed = (datetime.now(timezone.utc)-timedelta(seconds=181)).isoformat()
        for data in (self.b[1]["pages"][0]["receipt"], self.b[1]["sources"][0]):
            data["observed_at"] = observed
        with self.assertRaises(PermissionError):
            self.save(p, host_confirmed=True)
        self.c["records"] = [self.a, self.record("https://developer.mozilla.org/b", "b2", "Python other")]
        p = self.preview()
        self.route = 2
        with self.assertRaises(PermissionError):
            self.save(p, host_confirmed=True)
        self.assertFalse(list(self.root.iterdir()))

    def test_binding_session_revision_token_and_output_identity(self):
        p = self.preview()
        with self.assertRaises(PermissionError):
            self.report.preview("alice", "bob", self.task)
        with self.assertRaises(PermissionError):
            self.save(dict(p, sha256="0"*64), host_confirmed=True)
        self.c["revision"] = 1
        with self.assertRaises(PermissionError):
            self.save(p, host_confirmed=True)
        p = self.preview()
        previous = self.root.with_name("previous")
        self.root.rename(previous)
        self.root.mkdir()
        with self.assertRaises(Refused):
            self.save(p, host_confirmed=True)
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(list(previous.iterdir()))

    def test_scope_cancel_and_pending_new_read(self):
        p = self.preview()
        pending = self.desk.compare_prepare("alice", self.task, "https://www.w3.org/")
        with self.assertRaises(PermissionError):
            self.save(p, host_confirmed=True)
        self.desk.compare_cancel("alice", self.task)
        with self.assertRaises(PermissionError):
            self.save(p, host_confirmed=True)
        self.assertFalse(list(self.root.iterdir()))

    def test_authorized_actual_read_path_to_word_without_network(self):
        import origin_reader
        self.c["records"].clear()
        calls = []
        def read(url, route, guard):
            guard()
            calls.append(url)
            body = ("<html><head><title>Test only</title></head><body>"
                    f"<p>Python observation from synthetic page {url} for validation purpose.</p></body></html>")
            receipt = event(url, body.encode(), "TLSv1.3", b"test-only", 12, "article")
            receipt.update(trust="origin_tls", peer="8.8.8.8", addresses=["8.8.8.8"],
                           resolver="dns.google", redirects=0)
            return body, receipt
        with patch.object(origin_reader, "read", read):
            for url in ("https://docs.python.org/a", "https://developer.mozilla.org/b"):
                proposal = self.desk.request("alice", dict(action="compare_prepare",id=self.task,url=url))
                self.assertEqual(len(calls),len(self.c["records"]))
                self.desk.request("alice",dict(action="direct_read",id=proposal["id"],nonce=proposal["nonce"]))
            proposal = self.preview()
            saved = self.save(proposal,host_confirmed=True)
        self.assertEqual(len(calls),2)
        self.assertEqual(len(self.c["records"]),2)
        self.assertEqual(saved["writes"],1)
        self.assertTrue(Path(saved["path"]).is_file())
        self.assertIn("Python observation from synthetic page",saved["text"])
