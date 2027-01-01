"""Two real Windows file/process notifications, one live local multi-task inbox."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from goal_host import Denied, GoalHost
from index_jobs import IndexJobs
from local_projects import LocalProjects
from ports.environment.file_notice_outbox import initialize
from ports.environment.file_notice_session import FileNoticeSession
from ports.environment.process_lifecycle import _WindowsProcess
from ports.environment.process_notice_session import ProcessNoticeSession
from ports.environment.scoped_notice_inbox import ScopedNoticeInbox


class ScopedNoticeInboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        def connect():
            db=sqlite3.connect(root/"host.sqlite",timeout=2);db.row_factory=sqlite3.Row
            return db
        self.connect=connect
        self.host=GoalHost(connect)
        self.store=LocalProjects(root/"projects.sqlite")
        with closing(connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
                INSERT INTO memory_access VALUES('alice'); INSERT INTO memory_acl_epoch VALUES('alice',1);""")
            initialize(db)
        self.jobs=IndexJobs(connect,connect,self.host,self.store)
        folder=root/"project";folder.mkdir()
        self.source=folder/"observed.txt";self.source.write_bytes(b"synthetic")
        project=self.store.register("alice","synthetic",str(folder))
        self.store.select("alice",project)
        _,gen,catalog=self.store.source_catalog("alice")
        f=catalog["files"][0]
        self.file=FileNoticeSession(self.jobs,"alice");self.addCleanup(self.file.close)
        p=self.file.preview(gen,f["fileId"],f["sha256"])
        self.ft=self.file.decide(p["nonce"],confirmed=True)["token"]
        self.source.write_bytes(b"synthetic changed")
        child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(.5);raise SystemExit(0)"],
                               creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda:child.wait(timeout=5));self.child=child
        self.allowed=(child.pid,_WindowsProcess().created(int(child._handle)),"rev1")
        self.process=ProcessNoticeSession(self.jobs,"alice","session","process-task",self.resolve)
        self.addCleanup(self.process.close)
        p=self.process.preview("process-reg");self.pt=self.process.decide(p["nonce"],confirmed=True)["token"]
        self.entries=(("file-reg","file-task",self.file,self.ft),("process-reg","process-task",self.process,self.pt))
        self.inbox=ScopedNoticeInbox(self.jobs,"alice",lambda owner:self.entries if owner=="alice" else ())

    def resolve(self,*scope):
        return self.allowed if scope==("alice","session","process-task","process-reg") else None

    def read(self):
        return self.inbox.deliver(lambda x:x)["items"]

    def populate(self):
        self.child.wait(timeout=5)
        self.assertEqual(self.read(),[]) # Already completed/changed, but no host receipt yet.
        self.assertEqual(self.file.check(self.ft)["state"],"unread")
        self.assertEqual(self.process.check(self.pt)["state"],"unread")

    def test_actual_two_event_inbox_no_poll_ack_revoke(self):
        self.populate()
        with patch.object(self.file,"check",side_effect=AssertionError("must not poll")),patch.object(self.process,"check",side_effect=AssertionError("must not poll")):
            rows=self.read()
            self.assertEqual(len(rows),2)
            by={i["registrationId"]:i for i in rows}
            f,p=by["file-reg"],by["process-reg"]
            self.assertEqual((f["taskId"],f["status"],f["mode"]),("file-task","metadata_changed","metadata"))
            self.assertEqual((p["taskId"],p["status"],p["mode"]),("process-task","completed","process"))
            self.assertTrue(f["observedAt"] and p["observedAt"])
            with self.assertRaises(Denied):
                self.inbox.acknowledge("file-reg",p["receipt_key"])
            self.assertTrue(self.inbox.acknowledge("process-reg",p["receipt_key"])["opened"])
            self.assertEqual(self.read(),[f])
            with self.assertRaises(Denied):
                self.inbox.revoke("file-reg",f["receipt_key"],confirmed=False)
            self.assertEqual(self.read(),[f])
            self.assertEqual(self.inbox.revoke("file-reg",f["receipt_key"],confirmed=True),{"state":"revoked"})
            self.assertEqual(self.read(),[])
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT sum(opened) FROM file_notice_inbox").fetchone()[0],1)
        print("actual process + metadata events, 2 durable receipts, one acknowledged, one revoked, list never polled")

    def test_registry_rebind_and_acl_invalid_never_restore_history(self):
        self.populate()
        rows=self.read()
        f=rows[0]
        other=ScopedNoticeInbox(self.jobs,"bob",lambda _ : self.entries)
        with self.assertRaises(Denied):other.deliver(lambda _:self.fail("cross-owner"))
        old=self.entries;self.entries=(old[1],)
        with self.assertRaises(Denied):self.inbox.acknowledge("file-reg",f["receipt_key"])
        self.assertEqual(len(self.read()),1)
        self.allowed=(*self.allowed[:2],"new-revision")
        self.assertEqual(self.read(),[])
        self.entries=old
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=2 WHERE session='alice'")
        self.assertEqual(self.read(),[])
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],2)
        # Durable opaque rows remain, but no current visibility or old authority.

if __name__=="__main__":
    unittest.main(verbosity=2)
