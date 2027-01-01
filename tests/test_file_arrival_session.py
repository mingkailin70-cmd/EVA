"""Actual NTFS metadata + existing host durable notice receipts."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from goal_host import Denied, GoalHost
from index_jobs import IndexJobs
from local_projects import LocalProjects
from ports.environment.file_notice_outbox import initialize
from ports.environment.file_arrival_session import FileArrivalSession
from project_files import open_checked, identity, Close


class FileArrivalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root/"output"; self.root.mkdir()
        self.target = self.root/"daily.xlsx"
        handle = open_checked(self.root,True)
        try: rid = identity(handle)
        finally: Close(handle)
        self.allowed=(str(self.root),rid,self.target.name,"rev1")
        def connect():
            db=sqlite3.connect(root/"host.sqlite",timeout=2)
            db.row_factory=sqlite3.Row
            return db
        self.connect=connect
        self.host=GoalHost(connect)
        self.store=LocalProjects(root/"projects.sqlite")
        with closing(connect()) as db, db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                  CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
                  INSERT INTO memory_access VALUES('alice');
                  INSERT INTO memory_acl_epoch VALUES('alice',1);""")
            initialize(db)
        self.jobs=IndexJobs(connect,connect,self.host,self.store)
        self.s=FileArrivalSession(self.jobs,"alice","session","task",self.resolve)
        self.addCleanup(self.s.close)

    def resolve(self,*scope):
        return self.allowed if scope==("alice","session","task","synthetic") else None

    def enroll(self):
        p=self.s.preview("synthetic")
        self.assertEqual(p["filename"],self.target.name)
        self.assertEqual(p["directory"],str(self.root))
        result=self.s.decide(p["nonce"],confirmed=True)
        with self.assertRaises(Denied): self.s.decide(p["nonce"],confirmed=True)
        return result["token"]

    def test_exact_future_output_and_existing_durable_inbox(self):
        token=self.enroll()
        self.assertEqual(self.s.check(token),{"state":"awaiting_file"})
        (self.root/"different.xlsx").write_bytes(b"do not read")
        self.assertEqual(self.s.check(token),{"state":"awaiting_file"})
        with self.target.open("wb") as f:
            f.write(b"partial output, not a complete XLSX"); f.flush()
            got=self.s.check(token)
            self.assertEqual(got["state"],"unread")
            self.assertIn("未验证写入是否完成",got["content"])
            self.assertEqual(got,self.s.check(token))
        self.assertEqual(self.s.acknowledge(token,got["receipt_key"])["opened"],True)
        self.assertIsNone(self.s.root_handle); self.assertIsNone(self.s.file_handle)
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_outbox").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT status FROM file_notice_outbox").fetchone()[0],"file_appeared")
            self.assertEqual(db.execute("SELECT opened FROM file_notice_inbox").fetchone()[0],1)
        print("actual arrival receipt/inbox once, exact name, partial not claimed completed")

    def test_existing_replaced_revoked_and_link_refused(self):
        initial=self.s.preview("synthetic")
        self.target.write_bytes(b"arrived before permission")
        with self.assertRaises(Denied):self.s.decide(initial["nonce"],confirmed=True)
        with self.assertRaises(Denied):self.s.preview("synthetic")
        self.target.unlink()
        token=self.enroll()
        self.allowed=(*self.allowed[:3],"rev2")
        with self.assertRaises(Denied):self.s.check(token)
        self.assertIsNone(self.s.root_handle)
        token=self.enroll()
        other=self.root/"linked.xlsx";other.write_bytes(b"not approved")
        import os
        os.link(other,self.target)
        with self.assertRaises(Denied):self.s.check(token)
        self.assertIsNone(self.s.root_handle)
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],0)

    def test_quiet_replacement_and_expiry_no_notice(self):
        token=self.enroll()
        self.target.write_bytes(b"output")
        with patch("ports.environment.file_arrival_session._delivery",side_effect=lambda a,b:(b,False)):
            self.assertEqual(self.s.check(token),{"state":"pending"})
        self.target.unlink()
        self.target.write_bytes(b"replacement")
        with self.assertRaises(Denied):self.s.check(token)
        self.assertIsNone(self.s.file_handle)
        self.target.unlink()
        token=self.enroll()
        import time
        after=time.monotonic()+61
        with patch("ports.environment.file_arrival_session.time.monotonic",return_value=after):
            with self.assertRaises(Denied):self.s.check(token)
        self.assertIsNone(self.s.root_handle)
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],0)

if __name__=="__main__":
    unittest.main(verbosity=2)
