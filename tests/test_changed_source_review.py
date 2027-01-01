"""One real Windows NTFS+OOXML index refresh per isolated task; no user data."""
from contextlib import closing
from pathlib import Path
import hashlib
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from goal_host import GoalHost, Denied
from index_jobs import IndexJobs, initialize
from local_projects import LocalProjects
from ports.environment.changed_source_review import ChangedSourceReview
from tests import test_project_kb_cross_doc as office


class ChangedSourceReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.folder = root/"synthetic"
        self.folder.mkdir()
        self.doc = self.folder/"review.docx"
        office.docx(self.doc,"review amount 10 before")
        (self.folder/"unrelated.txt").write_text("review private-other-marker",encoding="utf8")
        self.old = hashlib.sha256(self.doc.read_bytes()).hexdigest()
        def connect():
            db=sqlite3.connect(root/"host.sqlite",timeout=2)
            db.row_factory=sqlite3.Row
            return db
        self.connect=connect
        self.host=GoalHost(connect)
        self.store=LocalProjects(root/"registry.sqlite")
        self.key=self.store.register("alice","test",str(self.folder))
        self.store.select("alice",self.key)
        with closing(connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
              CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
              INSERT INTO memory_access VALUES('alice');
              INSERT INTO memory_acl_epoch VALUES('alice',1);""")
            initialize(db)
        self.jobs=IndexJobs(connect,connect,self.host,self.store)
        _,base,catalog=self.store.source_catalog("alice")
        self.source=next(x for x in catalog["files"] if x["file"]=="review.docx")
        self.live=True
        self.w=self.jobs.enroll_file_notice("alice","session","task",self.key,base,
              self.source["fileId"],self.old,mode="refresh",
              approved=lambda *_:True,current=lambda *_:self.live,
              subscribed=lambda *_:True,enabled=lambda:True)
        self.addCleanup(self.w.close)
        self.review=ChangedSourceReview(self.w)

    def refresh(self):
        job,accepted=self.jobs.start("alice",self.key)
        self.assertEqual(accepted["state"],"accepted")
        self.jobs.run(job)
        status=self.jobs.status("alice",self.key)
        self.assertEqual(status["state"],"completed",status)
        return status

    def change(self):
        office.docx(self.doc,"review amount 20 after")
        status=self.refresh()
        self.assertEqual(status["sourceChanges"]["files"][0]["state"],"modified")
        self.w.capture()

    def preview(self):
        # Metadata alone is sufficient; no project content/NTFS source reads.
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("preview may not read files")):
            p=self.review.preview("review")
        self.assertNotIn("amount 20",str(p))
        self.assertNotIn("private-other-marker",str(p))
        return p

    def test_changed_word_current_version_cited_once(self):
        self.change()
        p=self.preview()
        self.assertEqual(p["state"],"preview")
        self.assertEqual(p["oldSha256"],self.old)
        raw=self.doc.read_bytes()
        self.assertEqual(p["newSha256"],hashlib.sha256(raw).hexdigest())
        sent=[]
        self.assertEqual(self.review.decide(p["nonce"],confirmed=True,
            send_one=lambda x:(sent.append(x),1)[1]),{"state":"delivered"})
        self.assertEqual(len(sent),1)
        body=sent[0]
        self.assertEqual(body["comparison"],"file_version_only")
        self.assertFalse(body["historicalContentAvailable"])
        citation=body["citations"][0]
        self.assertEqual(citation["quote"],"review amount 20 after")
        self.assertEqual(citation["locator"],"paragraph")
        self.assertEqual(citation["number"],1)
        self.assertEqual(citation["content_sha256"],p["newSha256"])
        self.assertEqual(citation["file_id"],self.source["fileId"])
        self.assertTrue(citation["ref"])
        self.assertNotIn("private-other-marker",str(body))
        self.assertNotIn("amount 10",str(body))
        self.assertEqual(self.doc.read_bytes(),raw)
        with self.assertRaises(Denied):
            self.review.decide(p["nonce"],confirmed=True,send_one=lambda _:self.fail("replayed"))

    def test_revocation_regrant_does_not_read_new_source(self):
        self.change()
        p=self.preview()
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1")
        with self.host.access_change("alice",True):
            with closing(self.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("revoked read")):
            with self.assertRaises(Denied):
                self.review.decide(p["nonce"],confirmed=True,send_one=lambda _:self.fail("revoked send"))

    def test_replaced_source_needs_separate_approval_no_reads(self):
        original=self.doc.read_bytes()
        stage=self.folder/"replacement.tmp"
        stage.write_bytes(original)
        os.replace(stage,self.doc)
        status=self.refresh()
        self.assertEqual(status["sourceChanges"]["files"][0]["state"],"replaced")
        self.w.capture()
        p=self.preview()
        self.assertEqual(p["state"],"source_reapproval_required")
        self.assertNotIn("nonce",p)

    def test_later_refresh_invalidates_exact_preview_no_reads(self):
        self.change()
        p=self.preview()
        office.docx(self.doc,"review amount 30 later")
        self.refresh()
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("obsolete read")):
            with self.assertRaises(Denied):
                self.review.decide(p["nonce"],confirmed=True,send_one=lambda _:self.fail("obsolete send"))

    def test_dismiss_expiry_and_disabled_no_reads(self):
        self.change()
        p=self.preview()
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("no approval read")):
            self.assertEqual(self.review.decide(p["nonce"],confirmed=False,send_one=lambda _:self.fail("dismissed send")),{"state":"dismissed"})
            with self.assertRaises(Denied):
                self.review.decide(p["nonce"],confirmed=True,send_one=lambda _:self.fail("replay"))
        self.w.enabled=lambda:False
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("disabled read")):
            with self.assertRaises(Denied):
                self.review.preview("review")
        self.w.enabled=lambda:True
        p=self.preview()
        self.w.observer.until=time.monotonic()-0.1
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("expired read")):
            with self.assertRaises(Denied):
                self.review.decide(p["nonce"],confirmed=True,send_one=lambda _:self.fail("expired send"))


if __name__=="__main__":
    unittest.main()
