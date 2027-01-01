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
    def test_real_inbox_enrolled_once_and_read_once(self):
        w = self.enroll(lambda *_: True)
        self.addCleanup(w.close)
        self.touch()
        w.capture()
        now = self.ready(w)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: w.deliver_inbox(now), range(2)))
        item = w.inbox_item(now=now)
        self.assertEqual(set(item), {"receipt_key", "content"})
        self.assertNotIn("edited.txt", item["content"])
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],1)
        self.assertIsNone(w.inbox_item(now=now, acknowledge="wrong"))
        self.active=False
        self.assertIsNone(w.inbox_item(now=now))
        self.assertIsNone(w.inbox_item(now=now, acknowledge=item["receipt_key"]))
        self.active=True
        self.assertTrue(w.inbox_item(now=now, acknowledge=item["receipt_key"])["opened"])
        self.assertIsNone(w.inbox_item(now=now))
        self.assertIsNone(w.inbox_item(now=now, acknowledge=item["receipt_key"]))

    def test_inbox_restart_after_accept_before_reconcile(self):
        w = self.watch("refresh")
        self.f.alter()
        self.f.run_job()
        w.capture()
        now = self.ready(w)
        with patch.object(w, "reconcile", side_effect=OSError):
            with self.assertRaises(OSError):
                w.deliver_inbox(now)
        self.assertIsNone(w.inbox_item(now=now))
        w.close()
        restored = self.restore(w, now, jobs=self.restarted_jobs())
        self.assertEqual(restored.deliver_inbox(now)["state"], "confirmed")
        self.assertTrue(restored.inbox_item(now=now)["content"])
        self.subscribed = False
        self.assertIsNone(restored.inbox_item(now=now))

    def test_inbox_lost_write_is_not_redelivered(self):
        w = self.watch()
        self.touch()
        w.capture()
        now = self.ready(w)
        with closing(self.f.connect()) as db, db:
            db.execute("CREATE TRIGGER drop_notice BEFORE INSERT ON file_notice_inbox BEGIN SELECT RAISE(IGNORE); END")
        self.assertEqual(w.deliver_inbox(now)["state"], "uncertain")
        with closing(self.f.connect()) as db, db:
            db.execute("DROP TRIGGER drop_notice")
        self.assertEqual(w.deliver_inbox(now)["state"], "uncertain")
        self.assertIsNone(w.inbox_item(now=now))

    def test_other_receiver_is_not_an_inbox_receipt(self):
        w = self.watch()
        self.touch()
        w.capture()
        now = self.ready(w)
        w.dispatch(self.sink, now)
        self.assertEqual(w.reconcile(self.receipt, now), "confirmed")
        self.assertIsNone(w.deliver_inbox(now))
        self.assertIsNone(w.inbox_item(now=now))

    def test_readback_fault_rolls_back_inbox_ack(self):
        w = self.watch()
        self.touch()
        w.capture()
        now = self.ready(w)
        key = w.deliver_inbox(now)["receipt_key"]
        with closing(self.f.connect()) as db, db:
            db.execute("CREATE TRIGGER drop_ack BEFORE UPDATE ON file_notice_inbox BEGIN SELECT RAISE(IGNORE); END")
        with self.assertRaises(Denied):
            w.inbox_item(now=now, acknowledge=key)
        self.assertEqual(w.inbox_item(now=now)["receipt_key"], key)

    def test_host_tick_enrollment_to_inbox_and_ack(self):
        w = self.enroll(lambda *_: True)
        self.addCleanup(w.close)
        self.touch()
        w.check_inbox()
        now = self.ready(w)
        with patch.object(w, "capture", side_effect=AssertionError("duplicate observation")):
            item = w.check_inbox(now=now)
            self.assertEqual(item["state"], "unread")
            self.assertEqual(item, w.check_inbox(now=now))
            self.assertTrue(w.inbox_item(now=now, acknowledge=item["receipt_key"])["opened"])
            self.assertIsNone(w.check_inbox(now=now))
        w.close()
        with self.assertRaises(Denied):
            w.check_inbox(now=now)

    def test_host_tick_no_change_does_not_extend_enrollment(self):
        w = self.enroll(lambda *_: True)
        self.addCleanup(w.close)
        self.assertIsNone(w.check_inbox())
        self.touch()
        self.assertIsNone(w.check_inbox())
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0], 0)

    def controller(self):
        from ports.environment.file_notice_session import FileNoticeSession
        controller = FileNoticeSession(self.f.jobs, "alice")
        self.addCleanup(controller.close)
        return controller

    def test_workspace_quiet_receipt_expires_before_delivery(self):
        from ports.environment.notice_actions import NoticeActions
        api = NoticeActions(self.f.jobs)
        def call(action, **kwargs):
            return api.handle("alice", dict(action="notice_"+action, session="alice", **kwargs))
        body, send = call("preview", **dict(zip(("generation","fileId","sha256"), self.binding[4:7])))
        send(lambda: 1)
        result, _ = call("decide", nonce=body["nonce"], confirmed=True)
        token = result["token"]
        expires, controller = api.entries["alice"]
        self.addCleanup(controller.close)
        self.touch()
        with patch("ports.event_notice.eligible", side_effect=lambda t: t + timedelta(hours=1)):
            status, send = call("check", token=token)
            self.assertEqual(status, {"state":"pending"})
            send(lambda: 1)
        with patch("ports.environment.notice_actions.time.monotonic", return_value=expires):
            with self.assertRaises(Denied):
                call("check", token=token)
        self.assertFalse(api.entries)
        self.assertIsNone(controller.watch)
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0], 0)

    def test_workspace_notice_actions(self):
        from ports.environment.notice_actions import NoticeActions
        api = NoticeActions(self.f.jobs)
        def call(action, **args):
            return api.handle("alice", dict(action="notice_"+action, session="alice", **args))
        binding = dict(zip(("generation","fileId","sha256"), self.binding[4:7]))
        with self.assertRaises(Denied):
            call("preview", path="untrusted", **binding)
        preview, commit = call("preview", **binding)
        commit(lambda: 1)
        with self.assertRaises(Denied):
            call("decide", nonce=preview["nonce"], confirmed=1)
        enrolled, _ = call("decide", nonce=preview["nonce"], confirmed=True)
        token = enrolled["token"]
        self.addCleanup(api.entries["alice"][1].close)
        with self.assertRaises(Denied):
            api.handle("bob", dict(action="notice_check", session="bob", token=token))
        self.touch()
        result, deliver = call("check", token=token)
        self.assertIn(result["state"], ("unread", "pending"))
        deliver(lambda: 1)
        self.assertEqual(call("revoke", token=token)[0]["state"], "revoked")
        with self.assertRaises(Denied):
            deliver(lambda: self.fail("revoked"))
        self.assertFalse(api.entries)

    def test_notice_preview_first_byte_fence(self):
        c = self.controller()
        args = self.binding[4:7]
        frame, commit = c.bound_preview(*args)
        with self.assertRaises(Denied):
            c.decide(frame["nonce"], confirmed=True)
        with self.assertRaises(OSError):
            commit(lambda: 0)
        with self.assertRaises(Denied):
            commit(lambda: self.fail("replayed"))
        self.assertIsNone(c.pending)
        _, stale = c.bound_preview(*args)
        frame, commit = c.bound_preview(*args)
        with self.assertRaises(Denied):
            stale(lambda: self.fail("obsolete"))
        commit(lambda: 1)
        self.assertEqual(c.decide(frame["nonce"], confirmed=False)["state"], "dismissed")
        _, closed = c.bound_preview(*args)
        c.close()
        with self.assertRaises(Denied):
            closed(lambda: self.fail("closed"))
        _, revoked = c.bound_preview(*args)
        with closing(self.f.connect()) as db, db:
            db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.assertRaises(Denied):
            revoked(lambda: self.fail("revoked"))
        self.assertIsNone(c.pending)

    def test_controller_consent_replay_and_revoke(self):
        c = self.controller()
        with patch.object(self.f.jobs, "enroll_file_notice", side_effect=AssertionError):
            n = c.preview(*self.binding[4:7])["nonce"]
            self.assertEqual(c.decide(n, confirmed=1)["state"], "dismissed")
            with self.assertRaises(Denied):
                c.decide(n, confirmed=True)
        n = c.preview(*self.binding[4:7])["nonce"]
        def decide(_):
            try:
                return c.decide(n, confirmed=True)["token"]
            except Denied:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            token, = filter(None, pool.map(decide, range(2)))
        with self.assertRaises(Denied):
            c.check("wrong")
        self.touch()
        self.assertIn(c.check(token)["state"], ("unread", "pending"))
        c.revoke(token)
        with self.assertRaises(Denied):
            c.check(token)

    def test_controller_expired_and_changed_permissions(self):
        c = self.controller()
        with patch.object(c, "clock", return_value=10):
            n = c.preview(*self.binding[4:7])["nonce"]
        with patch.object(c, "clock", return_value=70), self.assertRaises(Denied):
            c.decide(n, confirmed=True)
        n = c.preview(*self.binding[4:7])["nonce"]
        with closing(self.f.connect()) as db, db:
            db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.assertRaises(Denied):
            c.decide(n, confirmed=True)
        with self.assertRaises(Denied):
            c.preview(self.binding[4], "../outside", self.binding[6])

    def test_controller_abandonment_releases_pins_only_for_original_token(self):
        c = self.controller()
        n = c.preview(*self.binding[4:7])["nonce"]
        token = c.decide(n, confirmed=True)["token"]
        observer = c.watch.observer
        c._expire("previous")
        self.assertFalse(observer.closed)
        c._expire(token)
        self.assertTrue(observer.closed)
        self.assertIsNone(observer.handle)
        self.assertIsNone(observer.root_handle)
        with self.assertRaises(Denied):
            c.check(token)
