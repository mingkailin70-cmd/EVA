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

    def test_equal_titles_select_by_id_and_recheck_creation(self):
        import task_loop as tasks
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE goals(id INTEGER PRIMARY KEY, stopped INTEGER)")
            db.execute("CREATE TABLE goal_steps(entry_id INTEGER, goal_id INTEGER)")
            db.execute("UPDATE entries SET content='same'")
            rows=tasks.pending_rows(db,"今天",self.now,501)
            snapshot=tasks.agenda_snapshot(rows,tasks._periodic_slots(db,"今天",self.now))
            proof=tasks.completion_identity(db,rows)
            args=(db,"今天",self.now,snapshot,2,proof)
            self.assertEqual(tasks.completion_selection(*args)["id"],2)
            db.execute("UPDATE entries SET created='new instance' WHERE id=2")
            with self.assertRaises(PermissionError):
                tasks.completion_selection(*args)
            self.assertEqual(db.execute("SELECT SUM(done) FROM entries").fetchone()[0],0)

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

    def test_receipt_time_range_and_malformed_proof_fail_closed(self):
        result, code = self.loop.decide("owner", self.key, "confirm")
        self.assertEqual(code, 200)
        committed = self.now
        with closing(self.connect()) as db:
            proof, until = db.execute("SELECT snapshot,expires FROM task_move_receipts").fetchone()
        for seconds, snapshot, expiry in (
                (-1, proof, until), (86400, proof, until), (0, proof, "invalid"),
                (0, proof, float("inf")), (0, b"short", until)):
            with self.subTest(seconds=seconds, expiry=expiry):
                self.now = committed + timedelta(seconds=seconds)
                with closing(self.connect()) as db, db:
                    db.execute("UPDATE task_move_receipts SET snapshot=?,expires=?", (snapshot, expiry))
                loop = self.restart()
                status, code = loop.decide("owner", self.key, "status")
                self.assertEqual((code, status["state"], status["writes"]), (200, "unverified", 0))
                replay, code = loop.decide("owner", self.key, "confirm")
                self.assertEqual(code, 409)
                self.assertNotIn("state", replay)
                with closing(self.connect()) as db:
                    self.assertEqual(db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0], result["due"])

    def test_silent_receipt_loss_or_corruption_rolls_back_move(self):
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE task_move_receipts(receipt BLOB PRIMARY KEY, "
                       "task_id INTEGER NOT NULL, snapshot BLOB NOT NULL, expires REAL NOT NULL)")
        for body in ("SELECT RAISE(IGNORE)", "UPDATE task_move_receipts SET snapshot=x'00'"):
            with self.subTest(body=body):
                with closing(self.connect()) as db, db:
                    db.execute("DROP TRIGGER IF EXISTS damage")
                    timing = "BEFORE" if "IGNORE" in body else "AFTER"
                    db.execute(f"CREATE TRIGGER damage {timing} INSERT ON task_move_receipts "
                               f"BEGIN {body}; END")
                token = self.loop.review("owner", "今天")["proposal"]
                with self.assertRaisesRegex(sqlite3.IntegrityError, "receipt verification"):
                    self.loop.decide("owner", token, "confirm")
                self.assertEqual(self.restart().decide("owner", token, "status")[0]["state"], "unverified")
                with closing(self.connect()) as db:
                    self.assertEqual(db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0], self.due)
                    self.assertIsNone(db.execute("SELECT 1 FROM task_move_receipts").fetchone())

    def test_receipt_failure_rolls_back_move(self):
        with patch("task_loop._record_move", side_effect=sqlite3.IntegrityError):
            with self.assertRaises(sqlite3.IntegrityError):
                self.loop.decide("owner", self.key, "confirm")
        self.assertNotIn("state", self.restart().decide("owner", self.key, "confirm")[0])
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0], self.due)
