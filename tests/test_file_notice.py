from datetime import datetime, timezone, timedelta
import unittest
from tests import test_project_index_receipt as fixture
from ports.environment.file_refresh_observation import FileRefreshObservation
from ports.event_notice import pending_file_notices, pending_notices


class FileNoticeTests(unittest.TestCase):
    def test_real_refresh_then_notice(self):
        f = fixture.IndexReceiptTests("test_no_change_and_superseded_receipt")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        active = True
        key, gen, catalog = f.store.source_catalog("alice")
        events, watches = [], {}
        for item in catalog["files"]:
            binding = ("alice", "session", "task", key, item["fileId"], item["sha256"], gen, item["fileId"])
            watches[item["file"]] = FileRefreshObservation(
                f.jobs, *binding,
                lambda *args, bound=binding: active and args == bound)
        f.alter()
        _, result = f.run_job()
        target = result["sourceChanges"]["targetGeneration"]
        for watch in watches.values():
            watch.observe(lambda event: (events.append(event), 1)[1])

        def authorized(wid, base, revision):
            _, current, _ = f.store.source_catalog("alice")
            return active and base == gen and revision == target == current and wid in {
                item["fileId"] for item in catalog["files"]
            }
        now = datetime.now(timezone.utc)
        args = dict(now=now, enabled=True, authorized=authorized, subscribed=lambda *_: True)
        notices = pending_file_notices(events, **args)
        self.assertEqual(sorted(i["status"] for i in notices),
                         ["content_changed", "source_changed", "source_changed"])
        self.assertEqual(pending_file_notices(events + events, **args), notices)
        self.assertEqual(pending_file_notices(events, claimed=[i["receipt_key"] for i in notices], **args), [])
        self.assertEqual(pending_file_notices(events, **{**args, "subscribed": lambda *_: False}), [])
        self.assertTrue(all(set(i) == {"receipt_key", "watch_id", "status", "observed_at",
                                       "delivery", "ready", "content"} for i in notices))
        self.assertEqual(pending_notices(events, now=now, enabled=True, authorized=lambda *_: True), [])
        active = False
        self.assertEqual(pending_file_notices(events, **args), [])
        active = True
        f.run_job()
        self.assertEqual(pending_file_notices(events, **args), [])

    def test_quiet_time_conflict_and_age(self):
        now = datetime(2026, 12, 30, 16, tzinfo=timezone.utc)
        event = dict(watch_id="w", source_revision="a", target_revision="b",
                     observation="registered_refresh_receipt", status="content_changed",
                     observed_at=now.isoformat())
        args = dict(now=now, enabled=True, authorized=lambda *_: True, subscribed=lambda *_: True)
        n, = pending_file_notices([event], **args)
        self.assertFalse(n["ready"])
        self.assertEqual(n["delivery"], "2026-12-30T23:00:00+00:00")
        self.assertEqual(pending_file_notices([event, dict(event,status="source_changed")], **args), [])
        self.assertEqual(pending_file_notices([dict(event, observed_at=(now-timedelta(hours=25)).isoformat())], **args), [])
        self.assertEqual(pending_file_notices([dict(event, target_revision="a")], **args), [])
        self.assertEqual(pending_file_notices([dict(event, fileName="private.txt")], **args), [])
        self.assertEqual(pending_file_notices([event], **{**args, "enabled": False}), [])
