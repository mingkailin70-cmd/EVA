import subprocess
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from ports.environment.process_lifecycle import _WindowsProcess
from ports.environment.process_notice import ProcessNotice


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class TestProcessNotice(unittest.TestCase):
    def watch(self, code, *, mismatch=False):
        p = subprocess.Popen(
            [sys.executable, "-c", f"import time;time.sleep(.5);raise SystemExit({code})"],
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda: p.wait(timeout=10))
        identity = _WindowsProcess().created(int(p._handle)) + int(mismatch)
        binding = ("owner", "session", "task", "watch", "revision", p.pid, identity)
        state = {"authorized": True, "subscribed": True}
        watch = ProcessNotice(*binding[:3],
                             lambda *grant: state["authorized"] and grant == binding,
                             lambda *grant: state["subscribed"] and grant[:-1] == binding,
                             watch_id=binding[3], source_revision=binding[4],
                             pid=binding[5], started=binding[6])
        self.addCleanup(watch.close)
        return p, watch, state

    def test_real_exit_and_claim(self):
        for code in (0, 7):
            with self.subTest(code=code):
                p, watch, _ = self.watch(code)
                self.assertEqual(watch.poll(enabled=True), [])
                self.assertIsNotNone(watch._observation.handle)
                p.wait(timeout=5)
                candidates = watch.poll(enabled=True)
                self.assertEqual(len(candidates), 1)
                item = candidates[0]
                self.assertEqual(item["status"], "completed" if code == 0 else "failed")
                self.assertEqual(item["exit_code"], code)
                self.assertNotIn("pid", item)
                self.assertIsNone(watch._observation.handle)
                self.assertEqual(watch.poll(enabled=True), candidates)
                self.assertEqual(watch.poll(enabled=True, claimed=[item["receipt_key"]]), [])

    def test_disabled_and_unsubscribed(self):
        p, watch, state = self.watch(0)
        self.assertEqual(watch.poll(), [])
        self.assertIsNone(watch._observation.handle)
        watch.poll(enabled=True)
        p.wait(timeout=5)
        state["subscribed"] = False
        self.assertEqual(watch.poll(enabled=True), [])
        self.assertIsNone(watch._observation.handle)

    def test_revocation_before_and_during_candidate(self):
        p, watch, state = self.watch(7)
        watch.poll(enabled=True)
        p.wait(timeout=5)
        def revoke(*_):
            state["authorized"] = False
            return True
        watch.subscribed = revoke
        with self.assertRaises(PermissionError):
            watch.poll(enabled=True)
        self.assertIsNone(watch._observation.handle)
        self.assertIsNone(watch._terminal)
        with self.assertRaises(PermissionError):
            watch.poll(enabled=True)

    def test_wrong_identity_and_expiry(self):
        _, watch, _ = self.watch(0, mismatch=True)
        items = watch.poll(enabled=True)
        self.assertEqual(items[0]["status"], "source_changed")
        self.assertNotIn("exit_code", items[0])
        self.assertIsNone(watch._observation.handle)
        with patch("ports.environment.process_notice.time.monotonic",
                   return_value=watch._observation.until):
            with self.assertRaises(PermissionError):
                watch.poll(enabled=True)
        self.assertIsNone(watch._terminal)

    def test_quiet_window_preserved(self):
        p, watch, _ = self.watch(0)
        watch.poll(enabled=True)
        p.wait(timeout=5)
        # 23:00 Beijing time; candidate cannot be ready until next 07:00.
        instant = datetime(2026, 12, 31, 15, tzinfo=timezone.utc)
        with patch("ports.environment.process_lifecycle.datetime") as obsclock, \
             patch("ports.environment.process_notice.datetime") as noticeclock:
            obsclock.now.return_value = instant
            noticeclock.now.return_value = instant
            item = watch.poll(enabled=True)[0]
        self.assertFalse(item["ready"])
        self.assertEqual(item["delivery"], "2026-12-31T23:00:00+00:00")
        self.assertIsNone(watch._observation.handle)
