"""Real FileArrivalSession receipt through the existing scoped multi-task inbox."""
from contextlib import closing
import unittest
from unittest.mock import patch

from goal_host import Denied
from ports.environment.scoped_notice_inbox import ScopedNoticeInbox
from tests.test_file_arrival_session import FileArrivalTest


class ArrivalInboxIntegration(FileArrivalTest):
    def test_real_arrival_projected_once_and_acknowledged(self):
        token=self.enroll()
        entries=(("output-reg","task",self.s,token),)
        inbox=ScopedNoticeInbox(self.jobs,"alice",lambda name:entries)
        self.target.write_bytes(b"partial report, not complete")
        # Actual file exists but before the existing host tick, no receipt or projection.
        with patch.object(self.s,"check",side_effect=AssertionError("must not poll")):
            self.assertEqual(inbox.deliver(lambda x:x)["items"],[])
        native=self.s.check(token)
        self.assertEqual(native["state"],"unread")
        with patch.object(self.s,"check",side_effect=AssertionError("must not poll")):
            rows=inbox.deliver(lambda x:x)["items"]
            self.assertEqual(len(rows),1)
            item=rows[0]
            self.assertEqual((item["registrationId"],item["taskId"],item["mode"],item["status"]),
                             ("output-reg","task","arrival","file_appeared"))
            self.assertEqual(item["receipt_key"],native["receipt_key"])
            self.assertIn("未验证写入是否完成",item["content"])
            # Another task mapping may not inherit the original receipt.
            wrong=ScopedNoticeInbox(self.jobs,"alice",lambda _: (("output-reg","other-task",self.s,token),))
            with self.assertRaises(Denied):wrong.deliver(lambda _:self.fail("cross-task leak"))
            with self.assertRaises(Denied):inbox.acknowledge("output-reg","not-real-receipt")
            self.assertTrue(inbox.acknowledge("output-reg",item["receipt_key"])["opened"])
            self.assertEqual(inbox.deliver(lambda x:x)["items"],[])
        self.assertIsNone(self.s.root_handle);self.assertIsNone(self.s.file_handle)
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_notice_inbox").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT opened FROM file_notice_inbox").fetchone()[0],1)
        print("actual NTFS appearance -> original persisted receipt -> scoped inbox -> one read, no new poll")

if __name__=="__main__":
    suite=unittest.TestSuite([ArrivalInboxIntegration("test_real_arrival_projected_once_and_acknowledged")])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
