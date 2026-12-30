import unittest
from datetime import datetime, timezone, timedelta

from ports.event_notice import pending_notices

UTC = timezone.utc


class EventNoticeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 30, 7, tzinfo=UTC)
        self.event = dict(watch_id="watch-1", source_revision="r1",
                          status="completed", observed_at=self.now.isoformat(), exit_code=0)

    def notice(self, events, **kw):
        args = dict(now=self.now, authorized=lambda w, r: (w, r) == ("watch-1", "r1"),
                    enabled=True)
        args.update(kw)
        return pending_notices(events, **args)

    def test_completion_claim_and_replay(self):
        first = self.notice([self.event, self.event])
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0]["ready"])
        self.assertEqual(first[0]["status"], "completed")
        self.assertEqual(self.notice([self.event], claimed=[first[0]["receipt_key"]]), [])
        self.assertEqual(self.notice([self.event], authorized=lambda *a: False), [])
        self.assertEqual(self.notice([self.event], enabled=False), [])

    def test_quiet_delivery_and_restart_claim(self):
        observed = datetime(2026, 12, 30, 14, 1, tzinfo=UTC)
        event = dict(self.event, observed_at=observed.isoformat())
        held = self.notice([event], now=observed)[0]
        self.assertFalse(held["ready"])
        self.assertEqual(held["delivery"], "2026-12-30T23:00:00+00:00")
        due = self.notice([event], now=datetime(2026, 12, 30, 23, tzinfo=UTC))[0]
        self.assertTrue(due["ready"])
        self.assertEqual(due["receipt_key"], held["receipt_key"])

    def test_failure_unknown_and_anomaly(self):
        failure = dict(self.event, status="failed", exit_code=2)
        unknown = dict(self.event, status="exited_unknown", exit_code=None)
        unavail = dict(self.event, status="unavailable", exit_code=None)
        self.assertEqual(self.notice([failure])[0]["exit_code"], 2)
        self.assertNotIn("exit_code", self.notice([unknown])[0])
        self.assertEqual(len(self.notice([unavail, self.event])), 2)
        self.assertEqual(self.notice([failure, unknown]), [])

    def test_no_unsupported_or_stale_completion(self):
        items = [dict(self.event, status="running"),
                 dict(self.event, exit_code=None),
                 dict(self.event, status="failed", exit_code=0),
                 dict(self.event, source_revision="r2"),
                 dict(self.event, observed_at=(self.now-timedelta(days=2)).isoformat()),
                 dict(self.event, observed_at=(self.now+timedelta(seconds=1)).isoformat()),
                 dict(self.event, observed_at="2026-12-30T07:00:00")]
        self.assertEqual(self.notice(items), [])

    def test_non_process_observations_never_reach_process_authorization(self):
        events = [dict(self.event, observation=kind, status="source_changed", exit_code=None)
                  for kind in ("file_metadata_only", "registered_refresh_receipt", "other", None)]
        calls = []
        self.assertEqual(self.notice(events, authorized=lambda *args: calls.append(args) or True), [])
        self.assertEqual(calls, [])

    def test_authorization_exception_only_drops_affected_event(self):
        def authorize(watch, revision):
            if watch == "revoked":
                raise PermissionError()
            return True
        events = [dict(self.event, watch_id="revoked"), self.event]
        self.assertEqual(self.notice(events, authorized=authorize), self.notice([self.event]))

    def test_sensitive_metadata_never_copied(self):
        event = dict(self.event, pid=17, command_line="secret", title="secret")
        result = self.notice([event])[0]
        self.assertNotIn("pid", result)
        self.assertNotIn("secret", str(result))


if __name__ == "__main__":
    unittest.main()
