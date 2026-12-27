from datetime import datetime
import sqlite3
import unittest

import goals_local
import life
import reschedule
import weekly_review


class Reschedule(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, 8, tzinfo=life.BJ)
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,kind TEXT,content TEXT,due TEXT,done INTEGER)")
        goals_local.initialize(db)
        life.initialize(db)
        weekly_review.initialize(db)
        db.execute("INSERT INTO memory_access VALUES('a')")
        db.execute("INSERT INTO goals VALUES(1,'学习',NULL,0,0)")
        db.execute("""INSERT INTO life_rules VALUES(1,'reminder','早会','daily','08:30',0,
                    '2026-12-01T00:00:00+08:00')""")

    def add(self, key, clock, done=False, other=False):
        due = "2026-12-21T" + clock + ":00+08:00" if clock else None
        self.db.execute("INSERT INTO entries VALUES(?,'task','练习',?,?)", (key, due, done))
        if not other:
            self.db.execute("INSERT INTO goal_steps VALUES(1,?)", (key,))
            self.db.execute("UPDATE goals SET total=total+1 WHERE id=1")

    def view(self):
        return reschedule.preview(self.db, "a", 1, self.now)

    def test_preview_only(self):
        self.add(1, "07:00")
        self.add(2, "09:00", done=True)
        self.add(3, "08:30")
        self.add(4, "08:00", other=True)
        self.add(5, "10:00")
        count = self.db.total_changes
        result = self.view()
        self.assertEqual(result["completed_preserved"], ["2"])
        self.assertEqual([(i["id"], i["due"]) for i in result["items"]],
                         [(1, "2026-12-21T01:30:00+00:00"), (3, "2026-12-21T02:30:00+00:00")])
        self.assertEqual(self.db.total_changes, count)

    def test_ongoing_and_future(self):
        self.add(1, "07:55")
        self.add(2, None)
        self.add(3, None)
        self.db.execute("UPDATE entries SET due='2027-01-01T23:00:00+08:00' WHERE id=3")
        self.assertEqual([i["id"] for i in self.view()["items"]], [2])
        self.assertEqual(self.view()["items"][0]["due"], "2026-12-21T01:00:00+00:00")

    def test_permissions_and_revision(self):
        self.assertRaises(ValueError, reschedule.preview, self.db, "b", 1, self.now)
        self.add(9,"09:00",done=True)
        version = self.view()["rev"]
        self.add(1, "08:10", other=True)
        self.assertGreater(self.view()["rev"], version)
        self.db.execute("UPDATE goals SET stopped=1")
        self.assertRaises(ValueError, self.view)

    def test_last_minute_is_still_ongoing(self):
        self.add(1, "07:31")
        self.assertEqual(self.view()["items"], [])
