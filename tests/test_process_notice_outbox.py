"""Real Windows processes, shared SQLite state machine and synthetic local receipts."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import unittest
from unittest.mock import patch

from goal_host import Denied, GoalHost
from index_jobs import IndexJobs
from local_projects import LocalProjects
from tests import test_project_index_receipt as fixture
from ports.environment.file_notice_outbox import FileNoticeOutbox, initialize
from ports.environment.process_notice_outbox import ProcessNoticeOutbox
from ports.environment.process_lifecycle import _WindowsProcess


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class ProcessOutboxTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.IndexReceiptTests("test_no_change_and_superseded_receipt")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        with closing(self.f.connect()) as db, db:
            initialize(db); initialize(db)
            db.execute("""CREATE TABLE local_receipts(
                owner TEXT, receipt_key TEXT, attempt TEXT PRIMARY KEY, state TEXT)""")
        self.active = self.subscribed = self.enabled = True
        self.allowed = None
        self.saw = []
        # Synthetic wall clock; observed Windows processes/exit codes are real.
        self.day = datetime(2026, 12, 31, 4, tzinfo=timezone.utc)

    def watch(self, code, *, mismatch=False):
        p = subprocess.Popen([sys.executable, "-c",
            f"import time;time.sleep(.7);raise SystemExit({code})"],
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda: p.wait(timeout=10))
        identity = _WindowsProcess().created(int(p._handle)) + int(mismatch)
        self.allowed = ("alice","session","task","process-watch","revision",p.pid,identity)
        w = self.from_binding(self.allowed)
        self.addCleanup(w.close)
        return p,w

    def from_binding(self, b, jobs=None):
        return ProcessNoticeOutbox(jobs or self.f.jobs,*b[:3],
            lambda *scope:self.active and scope==self.allowed,
            lambda *scope:self.subscribed and scope[:-1]==self.allowed,
            lambda:self.enabled,watch_id=b[3],source_revision=b[4],pid=b[5],started=b[6])

    def capture_at(self,w,instant):
        with (patch("ports.environment.process_lifecycle.datetime") as clock,
              patch("ports.environment.process_notice.datetime") as notice_clock):
            clock.now.return_value = notice_clock.now.return_value = instant
            return w.capture(instant)

    def finish(self,p,w,instant=None):
        self.assertIsNone(w.capture(self.day))
        self.assertIsNotNone(w.process._observation.handle)
        p.wait(timeout=5)
        result=self.capture_at(w,instant or self.day)
        self.assertIsNone(w.process._observation.handle)
        self.assertEqual(result["state"],"pending")
        return result

    def sink(self,owner,notice,*,state="confirmed",crash=False):
        with closing(self.f.connect()) as db,db:
            self.assertEqual(db.execute("SELECT state FROM file_notice_outbox").fetchone()[0],"uncertain")
            db.execute("INSERT INTO local_receipts VALUES(?,?,?,?)",
                       (owner,notice["receipt_key"],notice["attempt"],state))
        self.saw.append(dict(notice))
        if crash:
            raise OSError("synthetic receiver crash after committing receipt")

    def receipt(self,owner,key,attempt):
        with closing(self.f.connect()) as db:
            row=db.execute("SELECT state FROM local_receipts WHERE owner=? AND receipt_key=? AND attempt=?",
                           (owner,key,attempt)).fetchone()
        return row[0] if row else "unknown"

    def test_real_exit_failure_same_state_machine(self):
        p,w=self.watch(7)
        pending=self.finish(p,w)
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _:w.dispatch(self.sink,self.day),range(2)))
        self.assertEqual(sum(r is not None for r in results),1)
        self.assertEqual(self.saw[0]["status"],"failed")
        self.assertEqual(self.saw[0]["exit_code"],7)
        self.assertNotIn("pid",self.saw[0])
        self.assertEqual(w.reconcile(self.receipt,self.day),"confirmed")
        self.assertEqual(w.status(self.day)["receipt_key"],pending["receipt_key"])
        self.assertIsNone(w.dispatch(self.sink,self.day))
        with closing(self.f.connect()) as db:
            row=dict(db.execute("SELECT * FROM file_notice_outbox").fetchone())
            self.assertEqual(row["state"],"confirmed")
            for field in ("pid","started","exit_code","content"):
                self.assertNotIn(field,row)
            self.assertNotIn("process-watch",str(row))
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_claims").fetchone()[0],1)

    def test_zero_exit_authoritative_not_accepted_then_retry(self):
        p,w=self.watch(0)
        self.finish(p,w)
        first=w.dispatch(lambda *a:self.sink(*a,state="not_accepted"),self.day)
        self.assertEqual(self.saw[0]["status"],"completed")
        self.assertEqual(self.saw[0]["exit_code"],0)
        self.assertEqual(w.reconcile(self.receipt,self.day),"pending")
        second=w.dispatch(self.sink,self.day)
        self.assertNotEqual(first["attempt"],second["attempt"])
        self.assertEqual(first["receipt_key"],second["receipt_key"])
        self.assertEqual(w.reconcile(self.receipt,self.day),"confirmed")

    def test_crash_unknown_and_no_restart_authority(self):
        p,w=self.watch(0)
        self.finish(p,w)
        got=w.dispatch(lambda *a:self.sink(*a,crash=True),self.day)
        self.assertEqual(got["reason"],"receiver_outcome_unknown")
        self.assertIsNone(w.dispatch(self.sink,self.day))
        self.assertEqual(w.reconcile(lambda *_:"unknown",self.day),"uncertain")
        binding=w.binding
        w.close()
        restarted=IndexJobs(self.f.connect,self.f.fence,GoalHost(self.f.connect),
                            LocalProjects(self.f.regpath))
        with patch("ports.environment.process_notice_outbox.ProcessNotice",
                   side_effect=AssertionError("no re-open after restart")):
            with self.assertRaises(Denied):
                self.from_binding(binding,restarted)
        self.assertFalse(hasattr(ProcessNoticeOutbox,"restore"))
        self.assertIsNone(w.status(self.day))

    def test_quiet_then_expiry_no_deferred_grant(self):
        p,w=self.watch(0)
        quiet=datetime(2026,12,31,15,tzinfo=timezone.utc)
        self.finish(p,w,quiet)
        self.assertIsNone(w.dispatch(self.sink,quiet))
        self.assertEqual(w.status(quiet)["state"],"pending")
        expiry=w.process._observation.until
        with patch("ports.environment.process_notice.time.monotonic",return_value=expiry):
            self.assertIsNone(w.dispatch(self.sink,quiet+timedelta(hours=8)))
        self.assertIsNone(w.process)
        self.assertEqual(self.saw,[])

    def test_revocation_subscription_and_version(self):
        p,w=self.watch(0)
        self.finish(p,w)
        self.enabled=False
        self.assertIsNone(w.dispatch(self.sink,self.day))
        self.enabled=True
        self.subscribed=False
        self.assertIsNone(w.dispatch(self.sink,self.day))
        self.subscribed=True
        self.allowed=(*self.allowed[:4],"revision-2",*self.allowed[5:])
        self.assertIsNone(w.dispatch(self.sink,self.day))
        self.assertIsNone(w.process)
        self.allowed=w.binding
        self.assertIsNone(w.dispatch(self.sink,self.day))
        self.assertEqual(self.saw,[])

    def test_acl_epoch_revoke_reenable_does_not_reanimate(self):
        p,w=self.watch(7)
        self.finish(p,w)
        with self.f.host.access_change("alice",False):
            with closing(self.f.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.f.host.access_change("alice",True):
            with closing(self.f.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
        self.assertIsNone(w.dispatch(self.sink,self.day))
        self.assertIsNone(w.process)
        self.assertEqual(self.saw,[])

    def test_wrong_identity_is_anomaly_not_exit(self):
        p,w=self.watch(0,mismatch=True)
        queued=self.capture_at(w,self.day)
        self.assertEqual(queued["state"],"pending")
        self.assertIsNone(w.process._observation.handle)
        self.assertIsNotNone(w.dispatch(self.sink,self.day))
        self.assertEqual(self.saw[0]["status"],"source_changed")
        self.assertNotIn("exit_code",self.saw[0])

    def test_file_and_process_share_table_separate_receipt_domains(self):
        p,w=self.watch(0)
        self.finish(p,w)
        key,gen,catalog=self.f.store.source_catalog("alice")
        item=next(i for i in catalog["files"] if i["file"]=="edited.txt")
        b=("alice","session","task",key,gen,item["fileId"],item["sha256"],"process-watch")
        file_watch=FileNoticeOutbox(self.f.jobs,b,lambda *_:True,lambda *_:True,
                                   lambda:True,mode="metadata")
        self.addCleanup(file_watch.close)
        import os
        path=self.f.folder/"edited.txt"; st=path.stat()
        os.utime(path,ns=(st.st_atime_ns,st.st_mtime_ns+2_000_000_000))
        fqueued=file_watch.capture()
        self.assertNotEqual(fqueued["receipt_key"],w.status(self.day)["receipt_key"])
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_outbox").fetchone()[0],2)
        self.assertIsNotNone(w.dispatch(lambda *_:None,self.day))
        self.assertIsNone(w.dispatch(lambda *_:self.fail("duplicate"),self.day))
