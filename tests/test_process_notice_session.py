"""Independent host-only acceptance with short, real Windows child processes."""
from contextlib import closing
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from goal_host import Denied, GoalHost
from index_jobs import IndexJobs
from local_projects import LocalProjects
from ports.environment.file_notice_outbox import initialize
from ports.environment.process_lifecycle import _WindowsProcess
from ports.environment.process_notice_session import ProcessNoticeSession


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class ProcessSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        def connect():
            db = sqlite3.connect(root/"host.sqlite", timeout=2)
            db.row_factory = sqlite3.Row
            return db
        self.connect = connect
        self.host = GoalHost(connect)
        self.store = LocalProjects(root/"projects.sqlite")
        with closing(connect()) as db, db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
                INSERT INTO memory_access VALUES('alice');
                INSERT INTO memory_acl_epoch VALUES('alice',1);""")
            initialize(db)
        self.jobs = IndexJobs(connect,connect,self.host,self.store)
        self.allowed = None
        self.s = ProcessNoticeSession(self.jobs,"alice","session","task",self.resolve)
        self.addCleanup(self.s.close)

    def resolve(self, *scope):
        return self.allowed if scope == ("alice","session","task","synthetic-1") else None

    def start(self, exit_code=0, delay=1.2):
        p = subprocess.Popen([sys.executable,"-c",
            f"import time;time.sleep({delay});raise SystemExit({exit_code})"],
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda:p.wait(timeout=8))
        self.allowed = (p.pid,_WindowsProcess().created(int(p._handle)),"rev-1")
        return p

    def enroll(self):
        preview = self.s.preview("synthetic-1")
        return self.s.decide(preview["nonce"],confirmed=True)["token"]

    def test_real_completion_once_and_acknowledgement(self):
        p = self.start()
        token = self.enroll()
        obs = self.s.watch.process._observation
        self.assertTrue(obs.handle)
        self.assertEqual(self.s.check(token),{"state":"no_notice"})
        p.wait(timeout=5)
        # Test the existing quiet policy independently of wall clock.
        with patch("ports.event_notice._delivery",side_effect=lambda observed,now:(now,True)):
            got = self.s.check(token)
            self.assertEqual(got["state"],"unread")
            self.assertEqual(self.s.check(token),got)
            self.assertIsNone(obs.handle)
            with self.assertRaises(Denied):
                self.s.acknowledge(token,None)
            self.assertTrue(self.s.acknowledge(token,got["receipt_key"])["opened"])
            with self.assertRaises(Denied):
                self.s.acknowledge(token,got["receipt_key"])
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT opened FROM file_notice_inbox").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT status FROM file_notice_outbox").fetchone()[0],"completed")

    def test_real_failure_cancel_release_and_no_cross_owner(self):
        p = self.start(7)
        outsider = ProcessNoticeSession(self.jobs,"bob","session","task",self.resolve)
        with self.assertRaises(Denied):
            outsider.preview("synthetic-1")
        token = self.enroll()
        obs = self.s.watch.process._observation
        with self.assertRaises(Denied):
            self.s.revoke("false-token")
        p.wait(timeout=5)
        with patch("ports.event_notice._delivery",side_effect=lambda observed,now:(now,True)):
            self.assertEqual(self.s.check(token)["state"],"unread")
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT status FROM file_notice_outbox").fetchone()[0],"failed")
        self.assertEqual(self.s.revoke(token),{"state":"revoked"})
        self.assertIsNone(obs.handle)

    def test_scope_changes_preview_cancel_and_expiry(self):
        self.start()
        with self.assertRaises(Denied):
            self.s.preview("not-registered")
        first = self.s.preview("synthetic-1")
        self.assertEqual(self.s.decide(first["nonce"],confirmed=False),{"state":"dismissed"})
        with self.assertRaises(Denied):
            self.s.decide(first["nonce"],confirmed=True)
        second = self.s.preview("synthetic-1")
        self.allowed = (*self.allowed[:2],"rev-2")
        with self.assertRaises(Denied):
            self.s.decide(second["nonce"],confirmed=True)
        third = self.s.preview("synthetic-1")
        with patch("ports.environment.process_notice_session.time.monotonic",return_value=time.monotonic()+61):
            with self.assertRaises(Denied):
                self.s.decide(third["nonce"],confirmed=True)
        self.assertIsNone(self.s.watch)

    def test_concurrent_confirmation_and_acl_revoke_release(self):
        self.start()
        nonce = self.s.preview("synthetic-1")["nonce"]
        def confirm():
            try: return self.s.decide(nonce,confirmed=True)["token"]
            except Denied: return None
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _:confirm(),range(2)))
        tokens = [t for t in results if t]
        self.assertEqual(len(tokens),1)
        obs = self.s.watch.process._observation
        with self.host.access_change("alice",False):
            with closing(self.connect()) as db,db:
                db.execute("DELETE FROM memory_access")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1")
        with self.host.access_change("alice",True):
            with closing(self.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
        with self.assertRaises(Denied):
            self.s.check(tokens[0])
        self.assertIsNone(obs.handle)

    def test_registry_revoke_and_timer_release(self):
        self.start()
        token = self.enroll()
        obs = self.s.watch.process._observation
        self.allowed = None
        with self.assertRaises(Denied):
            self.s.check(token)
        self.assertIsNone(obs.handle)
        self.start()
        token = self.enroll()
        obs = self.s.watch.process._observation
        self.s._expire(token)
        self.assertIsNone(obs.handle)
        self.assertIsNone(self.s.active)

    def test_quiet_pending_not_sent_and_revoke_running(self):
        p = self.start()
        token = self.enroll()
        obs = self.s.watch.process._observation
        p.wait(timeout=5)
        with patch("ports.event_notice._delivery",side_effect=lambda observed,now:(now,False)):
            self.assertEqual(self.s.check(token),{"state":"pending"})
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],0)
        self.assertIsNone(obs.handle)
        self.s.revoke(token)
        self.start()
        token = self.enroll()
        obs = self.s.watch.process._observation
        self.assertTrue(obs.handle)
        self.s.revoke(token)
        self.assertIsNone(obs.handle)


if __name__=="__main__":
    unittest.main()
