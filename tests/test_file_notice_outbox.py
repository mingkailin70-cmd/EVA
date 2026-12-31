"""Real NTFS and host SQLite with a local synthetic receipt sink, no notifications."""
from contextlib import closing
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from unittest.mock import patch

from tests import test_project_index_receipt as fixture
from goal_host import Denied, GoalHost
from goal_watch import eligible
from index_jobs import IndexJobs
from local_projects import LocalProjects
from ports.environment.file_notice_watch import FileNoticeWatch
from ports.environment.file_notice_outbox import FileNoticeOutbox, initialize


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.IndexReceiptTests("test_no_change_and_superseded_receipt")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        with closing(self.f.connect()) as db,db:
            initialize(db);initialize(db)
            db.execute("""CREATE TABLE local_receipts(
                owner TEXT,receipt_key TEXT,attempt TEXT PRIMARY KEY,state TEXT)""")
        self.active=self.subscribed=self.enabled=True
        key,gen,catalog=self.f.store.source_catalog("alice")
        item=next(i for i in catalog["files"] if i["file"]=="edited.txt")
        self.binding=("alice","session","task",key,gen,item["fileId"],item["sha256"],"host-issued-watch")
        self.current=lambda *a:self.active and a==self.binding
        self.subscription=lambda b,s:self.subscribed and b==self.binding
        self.setting=lambda:self.enabled

    def watch(self, mode="metadata", old=False):
        kind=FileNoticeWatch if old else FileNoticeOutbox
        w=kind(self.f.jobs,self.binding,self.current,self.subscription,self.setting,mode=mode)
        self.addCleanup(w.close)
        return w

    def restore(self,w,now=None,*,jobs=None):
        r=FileNoticeOutbox.restore(jobs or self.f.jobs,self.binding,self.current,self.subscription,
                                  self.setting,mode=w.mode,now=now)
        self.addCleanup(r.close)
        return r

    def restarted_jobs(self):
        return IndexJobs(self.f.connect,self.f.fence,GoalHost(self.f.connect),LocalProjects(self.f.regpath))

    def touch(self):
        p=self.f.folder/"edited.txt";s=p.stat()
        os.utime(p,ns=(s.st_atime_ns,s.st_mtime_ns+2_000_000_000))

    @staticmethod
    def ready(w):
        return eligible(datetime.fromisoformat(w.event["observed_at"]))+timedelta(seconds=1)

    def sink(self, owner,n, state="confirmed", crash=False):
        with closing(self.f.connect()) as db,db:
            db.execute("INSERT INTO local_receipts VALUES(?,?,?,?)",(owner,n["receipt_key"],n["attempt"],state))
            self.assertEqual(db.execute("SELECT state FROM file_notice_outbox").fetchone()[0],"uncertain")
        if crash:
            raise OSError("synthetic crash after durable receipt")

    def receipt(self,owner,key,attempt):
        with closing(self.f.connect()) as db:
            row=db.execute("SELECT state FROM local_receipts WHERE owner=? AND receipt_key=? AND attempt=?",
                           (owner,key,attempt)).fetchone()
        return row[0] if row else "unknown"

    def test_pending_restart_actual_ntfs_to_durable_confirmation(self):
        w=self.watch("refresh")
        self.f.alter();self.f.run_job()
        self.assertEqual(w.capture()["state"],"pending")
        now=self.ready(w)
        w.close()
        with patch("ports.environment.file_notice_watch.FileRefreshObservation.__init__",
                   side_effect=AssertionError("no new observation on recovery")):
            r=self.restore(w,now,jobs=self.restarted_jobs())
        self.assertEqual(r.status(now)["state"],"pending")
        with closing(self.f.connect()) as db:
            persisted=dict(db.execute("SELECT * FROM file_notice_outbox").fetchone())
            self.assertNotIn("edited.txt",str(persisted));self.assertNotIn("new-content",str(persisted))
            self.assertNotIn(str(self.f.folder),str(persisted))
            self.assertNotIn("fileId",persisted);self.assertNotIn("body",persisted)
        handoff=r.dispatch(self.sink,now)
        self.assertEqual(handoff["state"],"uncertain")
        self.assertEqual(r.status(now)["state"],"uncertain")
        self.assertEqual(r.reconcile(self.receipt,now),"confirmed")
        self.assertEqual(r.status(now)["state"],"confirmed")
        self.assertIsNone(r.dispatch(self.sink,now))
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM local_receipts").fetchone()[0],1)

    def test_crash_after_receipt_and_unknown_failure_never_replay(self):
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        result=w.dispatch(lambda *a:self.sink(*a,crash=True),now)
        self.assertEqual(result["reason"],"receiver_outcome_unknown")
        r=self.restore(w,now,jobs=self.restarted_jobs())
        self.assertEqual(r.status(now)["state"],"uncertain")
        self.assertIsNone(r.dispatch(lambda *_:self.fail("blind repeat"),now))
        self.assertEqual(r.reconcile(lambda *_:"unknown",now),"uncertain")
        self.assertEqual(r.reconcile(self.receipt,now),"confirmed")

    def test_authoritative_not_accepted_can_try_once_again(self):
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        first=w.dispatch(lambda *a:self.sink(*a,state="not_accepted"),now)
        self.assertEqual(w.reconcile(self.receipt,now),"pending")
        second=w.dispatch(self.sink,now)
        self.assertNotEqual(first["attempt"],second["attempt"])
        self.assertEqual(first["receipt_key"],second["receipt_key"])
        self.assertEqual(w.reconcile(self.receipt,now),"confirmed")
        self.assertIsNone(w.dispatch(self.sink,now))

    def test_quiet_and_revocation_restart_blocked(self):
        w=self.watch();self.touch();w.capture()
        obs=datetime.fromisoformat(w.event["observed_at"])
        night=obs if eligible(obs)>obs else obs.replace(hour=14,minute=0,second=0,microsecond=0)
        if night<obs:night+=timedelta(days=1)
        self.assertIsNone(w.dispatch(lambda *_:self.fail("quiet"),night))
        self.assertEqual(w.status(night)["state"],"pending")
        now=self.ready(w)
        self.subscribed=False
        with self.assertRaises(Denied):self.restore(w,now)
        self.assertIsNone(w.status(now))
        self.subscribed=True
        self.enabled=False
        self.assertIsNone(w.dispatch(lambda *_:self.fail("disabled"),now))
        self.enabled=True
        self.active=False
        with self.assertRaises(Denied):self.restore(w,now)
        self.assertIsNone(w.status(now))
        self.active=True
        with self.f.host.access_change("alice",False):
            with closing(self.f.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.f.host.access_change("alice",True):
            with closing(self.f.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
        with self.assertRaises(Denied):self.restore(w,now)
        self.assertIsNone(w.dispatch(lambda *_:self.fail("revoked"),now))

    def test_new_generation_and_staleness_refuse_recovery(self):
        w=self.watch("refresh");self.f.alter();self.f.run_job();w.capture();now=self.ready(w)
        with self.assertRaises(Denied):self.restore(w,now+timedelta(days=2))
        self.f.run_job()
        with self.assertRaises(Denied):self.restore(w,now)
        self.assertIsNone(w.status(now))

    def test_legacy_claim_unknown_and_concurrent_dispatch(self):
        old=self.watch(old=True);w=self.watch();self.touch();old.capture();w.capture()
        now=max(self.ready(old),self.ready(w))
        self.assertIsNotNone(old.claim(now))
        self.assertIsNone(w.dispatch(lambda *_:self.fail("legacy repeat"),now))
        self.assertEqual(w.status(now)["state"],"uncertain")
        self.assertIsNone(w.status(now)["attempt"])
        self.assertIsNone(w.reconcile(lambda *_:"not_accepted",now))

    def test_two_dispatchers_single_attempt_and_revocation_before_confirmation(self):
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        r=self.restore(w,now)
        with ThreadPoolExecutor(2) as pool:
            attempts=list(pool.map(lambda x:x.dispatch(self.sink,now),[w,r]))
        self.assertEqual(sum(x is not None for x in attempts),1)
        def revoke(*a):
            self.active=False
            return "confirmed"
        self.assertIsNone(w.reconcile(revoke,now))
        self.assertIsNone(w.status(now))
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT state FROM file_notice_outbox").fetchone()[0],"uncertain")

    def test_failure_before_receipt_and_wrong_binding_no_replay(self):
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        def fail(*_):
            raise OSError("synthetic no receipt available")
        started=w.dispatch(fail,now)
        self.assertEqual(started["reason"],"receiver_outcome_unknown")
        r=self.restore(w,now,jobs=self.restarted_jobs())
        self.assertEqual(r.reconcile(self.receipt,now),"uncertain")
        self.assertIsNone(r.dispatch(lambda *_:self.fail("unproven retry"),now))
        wrong=(*self.binding[:-1],"not-the-original-enrollment")
        with self.assertRaises(Denied):
            FileNoticeOutbox.restore(self.f.jobs,wrong,lambda *_:True,lambda *_:True,lambda:True,
                                     mode="metadata",now=now)
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM local_receipts").fetchone()[0],0)

    def test_ignored_confirmation_cannot_claim_success(self):
        import sqlite3
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        first=w.dispatch(self.sink,now)
        with closing(self.f.connect()) as db,db:
            db.execute("""CREATE TRIGGER drop_confirmation BEFORE UPDATE ON file_notice_outbox
                WHEN NEW.state='confirmed' BEGIN SELECT RAISE(IGNORE); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            w.reconcile(self.receipt,now)
        r=self.restore(w,now,jobs=self.restarted_jobs())
        self.assertEqual(r.status(now)["state"],"uncertain")
        self.assertEqual(r.status(now)["attempt"],first["attempt"])
        self.assertIsNone(r.dispatch(lambda *_:self.fail("duplicate"),now))

    def test_tampered_retry_rolls_back_claim_deletion(self):
        import sqlite3
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        first=w.dispatch(lambda *a:self.sink(*a,state="not_accepted"),now)
        with closing(self.f.connect()) as db,db:
            db.execute("""CREATE TRIGGER corrupt_retry AFTER UPDATE ON file_notice_outbox
                WHEN NEW.state='pending' BEGIN UPDATE file_notice_outbox SET state='confirmed'; END""")
        with self.assertRaises(sqlite3.IntegrityError):
            w.reconcile(self.receipt,now)
        self.assertEqual(w.status(now)["state"],"uncertain")
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT receipt_key FROM file_notice_claims").fetchone()[0],first["receipt_key"])

    def test_closed_instance_cannot_deliver_reloaded_notice(self):
        w=self.watch();self.touch();w.capture();now=self.ready(w)
        w.close()
        calls=[]
        self.assertIsNone(w.dispatch(lambda *a:calls.append(a),now))
        self.assertEqual(calls,[])
        self.assertIsNone(w.status(now))
        self.assertIsNotNone(self.restore(w,now).dispatch(self.sink,now))

    def enroll(self,approved):
        return self.f.jobs.enroll_file_notice(*self.binding[:-1],mode="metadata",
            approved=approved,current=lambda *args:self.active and args[:-1]==self.binding[:-1],
            subscribed=lambda b,s:self.subscribed and b[:-1]==self.binding[:-1],enabled=self.setting)

    def test_host_grant_is_scoped_and_rechecked(self):
        with self.assertRaises(Denied):
            self.enroll(lambda *_:False)
        def changed(mode,binding):
            with closing(self.f.connect()) as db,db:
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
            return True
        with self.assertRaises(Denied):
            self.enroll(changed)
        grants=[]
        def approve(mode,binding):
            grants.append((mode,binding))
            return True
        w=self.enroll(approve)
        self.addCleanup(w.close)
        self.assertEqual(grants,[("metadata",w.binding)])
        self.assertEqual(w.binding[:-1],self.binding[:-1])
        self.assertNotEqual(w.binding[-1],self.binding[-1])
        self.touch()
        self.assertEqual(w.capture()["state"],"pending")
        self.active=False
        self.assertIsNone(w.dispatch(self.sink,self.ready(w)))
