from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from task_loop import TaskLoop


class MoveRecovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "tasks.db"
        self.now = datetime(2026, 6, 1, 1, tzinfo=timezone.utc)
        self.due = (self.now + timedelta(hours=1)).isoformat()
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY, kind TEXT, content TEXT,"
                       "due TEXT, done INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP)")
            db.executemany("INSERT INTO entries(kind,content,due) VALUES('task',?,?)",
                           [("alpha", self.due), ("beta", self.due)])
        self.loop = self.restart()
        self.key = self.loop.review("owner", "今天")["proposal"]

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def restart(self):
        return TaskLoop(self.connect, now=lambda: self.now)

    def test_read_only_status_never_consumes_or_replays_proposal(self):
        def status(loop,owner):
            result,code=loop.decide(owner,self.key,"status")
            self.assertEqual((code,result["writes"]),(200,0))
            return result["state"]
        self.assertEqual(status(self.loop,"owner"),"unverified")
        self.assertIn(self.key,self.loop.pending)
        self.assertEqual(self.loop.decide("owner",self.key,"confirm")[1],200)
        loop=self.restart()
        self.assertEqual(status(loop,"other"),"unverified")
        self.assertEqual(status(loop,"owner"),"already_verified")
        with closing(self.connect()) as db, db:
            db.execute("UPDATE entries SET done=1")
        self.assertEqual(status(loop,"owner"),"changed_since_commit")

    def test_lost_response_restart_and_later_edit(self):
        result, status = self.loop.decide("owner", self.key, "confirm")
        self.assertEqual(status, 200)
        loop = self.restart()
        self.assertNotIn("state", loop.decide("other", self.key, "confirm")[0])
        replay, status = loop.decide("owner", self.key, "confirm")
        self.assertEqual((status, replay["state"], replay["writes"]), (409, "already_verified", 0))
        with closing(self.connect()) as db, db:
            self.assertEqual(db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0], result["due"])
            db.execute("UPDATE entries SET due=? WHERE id=2", (self.due,))
        changed, status = loop.decide("owner", self.key, "confirm")
        self.assertEqual((status, changed["state"], changed["writes"]), (409, "changed_since_commit", 0))
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0], self.due)
        self.now += timedelta(days=1)
        self.assertNotIn("state", loop.decide("owner", self.key, "confirm")[0])

    def test_no_authority_after_restart_or_dismissal(self):
        self.assertNotIn("state", self.restart().decide("owner", self.key, "confirm")[0])
        self.assertEqual(self.loop.decide("owner", self.key, "dismiss")[1], 200)
        self.assertNotIn("state", self.loop.decide("owner", self.key, "confirm")[0])

    def test_receipt_failure_rolls_back_move(self):
        with patch("task_loop._record_move", side_effect=sqlite3.IntegrityError):
            with self.assertRaises(sqlite3.IntegrityError):
                self.loop.decide("owner", self.key, "confirm")
        self.assertNotIn("state", self.restart().decide("owner", self.key, "confirm")[0])
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0], self.due)
