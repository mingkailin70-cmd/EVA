"""End-to-end refresh-session -> actual local receipt -> explicit new Word read."""
from contextlib import closing
from pathlib import Path
import hashlib
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from goal_host import Denied, GoalHost
from index_jobs import IndexJobs, initialize
from local_projects import LocalProjects
from ports.environment.file_notice_session import FileNoticeSession
from tests import test_project_kb_cross_doc as office


class RefreshSessionJointTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        folder=root/"synthetic";folder.mkdir()
        self.doc=folder/"review.docx"
        office.docx(self.doc,"review amount 10 before")
        (folder/"unrelated.txt").write_text("review unrelated-private-marker",encoding="utf8")
        def connect():
            d=sqlite3.connect(root/"host.sqlite",timeout=2)
            d.row_factory=sqlite3.Row
            return d
        self.connect=connect
        self.host=GoalHost(connect)
        self.store=LocalProjects(root/"registry.sqlite")
        self.key=self.store.register("alice","project",str(folder))
        self.store.select("alice",self.key)
        with closing(connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
                INSERT INTO memory_access VALUES('alice');
                INSERT INTO memory_acl_epoch VALUES('alice',1);""")
            initialize(db)
        self.jobs=IndexJobs(connect,connect,self.host,self.store)
        _,gen,catalog=self.store.source_catalog("alice")
        item=next(x for x in catalog["files"] if x["file"]=="review.docx")
        self.args=(gen,item["fileId"],item["sha256"])
        self.clock=[time.monotonic()]
        self.s=FileNoticeSession(self.jobs,"alice",clock=lambda:self.clock[0])
        self.addCleanup(self.s.close)

    def enroll(self,mode="refresh"):
        p=self.s.preview(*self.args,mode=mode)
        self.assertEqual(p["mode"],mode)
        return self.s.decide(p["nonce"],confirmed=True)["token"]

    def test_refresh_to_durable_receipt_ack_and_new_source_read(self):
        token=self.enroll()
        watch=self.s.watch
        # 采用既有IndexJobs：会话未自行创建索引任务，开始前不会消耗一次观察。
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM project_index_jobs").fetchone()[0],0)
        self.assertEqual(self.s.check(token),{"state":"awaiting_refresh"})
        self.assertFalse(watch.captured)
        office.docx(self.doc,"review amount 20 after")
        job,accepted=self.jobs.start("alice",self.key)
        self.assertEqual(accepted["state"],"accepted")
        with self.assertRaises(Denied):
            self.s.bind_refresh(token,"wrong")
        self.assertEqual(self.s.bind_refresh(token,job["job"])["state"],"awaiting_refresh")
        self.assertEqual(self.s.check(token),{"state":"awaiting_refresh"})
        self.assertFalse(watch.captured)
        self.jobs.run(job)
        self.assertEqual(self.jobs.status("alice",self.key)["state"],"completed")
        # Clock policy controlled for reproducibility; DB claims and receipts are real.
        with patch("ports.event_notice._delivery",side_effect=lambda observed,now:(now,True)):
            item=self.s.check(token)
            self.assertEqual(item["state"],"unread")
            receipt=item["receipt_key"]
            with closing(self.connect()) as db:
                row=db.execute("SELECT state,receipt_key,attempt FROM file_notice_outbox").fetchone()
                inbox=db.execute("SELECT receipt_key,attempt,opened FROM file_notice_inbox").fetchone()
                self.assertEqual((row["state"],row["receipt_key"]),("confirmed",receipt))
                self.assertEqual((inbox["receipt_key"],inbox["attempt"],inbox["opened"]),
                                 (receipt,row["attempt"],0))
            with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("preview cannot read")):
                with self.assertRaises(Denied):
                    self.s.preview_review(token,"fake-receipt","review")
                self.assertTrue(self.s.acknowledge(token,receipt)["opened"])
                preview=self.s.preview_review(token,receipt,"review")
            self.assertEqual(preview["state"],"preview")
            self.assertNotIn("amount 20",str(preview))
            sent=[]
            self.assertEqual(self.s.decide_review(token,preview["nonce"],confirmed=True,
                send_one=lambda x:(sent.append(x),1)[1]),{"state":"delivered"})
            self.assertTrue(watch.closed)
            self.assertIsNone(self.s.active)
            self.assertEqual(len(sent),1)
            c=sent[0]["citations"][0]
            self.assertEqual((c["quote"],c["locator"],c["number"]),
                             ("review amount 20 after","paragraph",1))
            self.assertEqual(c["content_sha256"],hashlib.sha256(self.doc.read_bytes()).hexdigest())
            self.assertNotIn("unrelated-private-marker",str(sent))
            with self.assertRaises(Denied):
                self.s.decide_review(token,preview["nonce"],confirmed=True,
                    send_one=lambda _:self.fail("replay"))
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT opened FROM file_notice_inbox").fetchone()[0],1)

    def test_refresh_expiry_and_acl_revoke_release_session(self):
        token=self.enroll()
        w=self.s.watch
        self.clock[0]+=61
        with self.assertRaises(Denied):
            self.s.check(token)
        self.assertTrue(w.closed)
        self.assertIsNone(self.s.watch)
        self.clock[0]=time.monotonic()
        token=self.enroll()
        w=self.s.watch
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1")
        with patch("project_files.PinnedFiles.__init__",side_effect=AssertionError("revoked read")):
            with self.assertRaises(Denied):
                self.s.check(token)
        self.assertTrue(w.closed)
        self.assertIsNone(self.s.watch)

    def test_existing_metadata_default_and_handle_release(self):
        p=self.s.preview(*self.args)
        self.assertEqual(p["mode"],"metadata")
        token=self.s.decide(p["nonce"],confirmed=True)["token"]
        observer=self.s.watch.observer
        self.assertIsNotNone(observer.handle)
        st=self.doc.stat()
        os.utime(self.doc,ns=(st.st_atime_ns,st.st_mtime_ns+2_000_000_000))
        with patch("ports.event_notice._delivery",side_effect=lambda observed,now:(now,True)):
            item=self.s.check(token)
            self.assertEqual(item["state"],"unread")
            self.assertTrue(observer.closed)
            self.assertIsNone(observer.handle)
            with self.assertRaises(Denied):
                self.s.preview_review(token,item["receipt_key"],"review")
        self.s.revoke(token)
        self.assertIsNone(self.s.watch)


if __name__=="__main__":
    unittest.main()
