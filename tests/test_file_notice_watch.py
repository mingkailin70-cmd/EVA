"""Synthetic on-disk NTFS + actual host SQLite, no delivery."""
import os
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import unittest

from tests import test_project_index_receipt as fixture
from ports.environment.file_notice_watch import FileNoticeWatch, initialize
from goal_host import Denied


class FileNoticeWatchTest(unittest.TestCase):
    def setUp(self):
        self.f = fixture.IndexReceiptTests("test_no_change_and_superseded_receipt")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        with closing(self.f.connect()) as db, db:
            initialize(db)
        self.active = self.subscribed = self.enabled = True
        self.args = ("alice", "session", "task")
        self.key, self.gen, self.catalog = self.f.store.source_catalog("alice")

    def watch(self, name="edited.txt", mode="refresh"):
        item = next(i for i in self.catalog["files"] if i["file"] == name)
        binding = (*self.args, self.key, self.gen, item["fileId"], item["sha256"], "test-"+item["fileId"])
        watch = FileNoticeWatch(self.f.jobs, binding,
            lambda *a: self.active and a == binding,
            lambda b, status: self.subscribed and b == binding,
            lambda: self.enabled, mode=mode)
        self.addCleanup(watch.close)
        return watch

    @staticmethod
    def after(watch):
        obs = datetime.fromisoformat(watch.event["observed_at"])
        from goal_watch import eligible
        return eligible(obs) + timedelta(seconds=1)

    def test_real_refresh_and_atomic_concurrent_claim(self):
        a,b = self.watch(),self.watch()
        self.f.alter();self.f.run_job()
        a.capture();b.capture()
        now=max(self.after(a),self.after(b))
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda w:w.claim(now),[a,b]))
        candidates=[r for r in results if r]
        self.assertEqual(len(candidates),1)
        self.assertEqual(candidates[0]["status"],"content_changed")
        self.assertEqual(set(candidates[0]),{"receipt_key","watch_id","status","observed_at","delivery","ready","content"})
        self.assertIsNone(a.claim(now))
        self.assertIsNone(b.claim(now))
        with closing(self.f.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_claims").fetchone()[0],1)

    def test_metadata_quiet_and_revoked_subscription(self):
        a=self.watch(mode="metadata")
        path=self.f.folder/"edited.txt"; st=path.stat()
        os.utime(path,ns=(st.st_atime_ns,st.st_mtime_ns+2_000_000_000))
        a.capture()
        self.assertEqual(a.event["status"],"metadata_changed")
        self.subscribed=False
        self.assertIsNone(a.claim(self.after(a)))
        self.subscribed=True
        self.enabled=False
        self.assertIsNone(a.claim(self.after(a)))
        self.enabled=True
        obs=datetime.fromisoformat(a.event["observed_at"])
        from goal_watch import eligible
        night=obs if eligible(obs)>obs else obs.replace(hour=14,minute=0,second=0,microsecond=0)
        if night<obs:night+=timedelta(days=1)
        self.assertIsNone(a.claim(night))
        self.active=False
        self.assertIsNone(a.claim(self.after(a)))

    def test_metadata_ready_once_and_revoke_during_subscription(self):
        a=self.watch(mode="metadata")
        path=self.f.folder/"edited.txt"; st=path.stat()
        os.utime(path,ns=(st.st_atime_ns,st.st_mtime_ns+2_000_000_000))
        a.capture()
        with self.assertRaises(Denied):a.capture()
        original=a.subscribed
        def revoke(*args):
            self.active=False
            return True
        a.subscribed=revoke
        self.assertIsNone(a.claim(self.after(a)))
        self.active=True; a.subscribed=original
        self.assertEqual(a.claim(self.after(a))["status"],"metadata_changed")
        self.assertIsNone(a.claim(self.after(a)))

    def test_refresh_stale_and_acl_regrant(self):
        a=self.watch();self.f.alter();self.f.run_job();a.capture()
        now=self.after(a)
        with self.f.host.access_change("alice",False):
            with closing(self.f.connect()) as db,db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
                db.execute("UPDATE memory_acl_epoch SET rev=rev+1 WHERE session='alice'")
        with self.f.host.access_change("alice",True):
            with closing(self.f.connect()) as db,db:
                db.execute("INSERT INTO memory_access VALUES('alice')")
        self.assertIsNone(a.claim(now))
        self.f.run_job()
        self.assertIsNone(a.claim(now))

    def test_refresh_grant_revoked_before_capture_and_old_version(self):
        a,b=self.watch(),self.watch()
        self.f.alter();self.f.run_job();a.capture()
        self.active=False
        with self.assertRaises(Denied):b.capture()
        self.active=True
        self.f.run_job()
        self.assertIsNone(a.claim(self.after(a)))


if __name__=="__main__":
    unittest.main()
