from contextlib import closing
from datetime import datetime, timedelta
from unittest import TestCase

import life
import weekly_review
from tests import test_move_lifecycle


class WeeklyOccupiedSeconds(TestCase):
    def setUp(self):
        self.fixture = test_move_lifecycle.MoveLifecycle()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.now = datetime(2026, 12, 21, 12, tzinfo=life.BJ)
        self.fixture.write("INSERT INTO entries(kind,content) VALUES('memory',?)",
                           ("\u6211\u7684\u5b66\u4e60\u76ee\u6807\u662f\u82f1\u8bed",))

    def preview(self):
        with closing(self.fixture.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return weekly_review.change(db, dict(action="review_week", session="a",
                slots=["0 19:00", "2 19:00", "4 19:00"]), self.now)

    def confirm(self, token):
        with closing(self.fixture.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return weekly_review.change(db, dict(action="confirm_week", session="a", token=token), self.now)

    def test_other_goal_seconds_prevent_full_half_hour(self):
        self.fixture.goal(7, datetime(2026, 12, 28, 19, 0, 59, tzinfo=life.BJ))
        before = self.fixture.snapshot()
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(self.fixture.snapshot(), before)

    def test_other_goal_seconds_shift_and_confirm_without_overlap(self):
        busy = datetime(2026, 12, 28, 18, 45, 59, tzinfo=life.BJ)
        eid, = self.fixture.goal(7, busy)
        before = self.fixture.snapshot()
        view = self.preview()
        due = datetime.fromisoformat(view["items"][0]["due"]).astimezone(life.BJ)
        self.assertEqual(due, busy.replace(second=0) + timedelta(minutes=31))
        self.assertGreaterEqual(due, busy + timedelta(minutes=30))
        self.assertEqual(self.fixture.snapshot(), before)
        self.assertTrue(self.confirm(view["token"])["ok"])
        self.assertEqual(self.fixture.query("SELECT id,due FROM entries WHERE id="+str(eid)), [(eid,busy.isoformat())])
