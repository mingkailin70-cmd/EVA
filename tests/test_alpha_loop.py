"""Synthetic SQLite observations, constrained planner, no external services."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from agent_loop import AgentLoop


class ObservationDrivenPlan(TestCase):
    now = datetime(2027, 1, 2, 1, tzinfo=timezone.utc)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "schedule.sqlite"
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,content,due,kind,done)")
            db.execute("INSERT INTO entries VALUES(1,'private-a','2027-01-02T02:30:00+00:00','task',0)")

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def test_preview_visibility_depends_on_actual_conflict(self):
        frames = []
        def planner(frame, stop):
            frames.append(frame)
            if "tasks.conflicts" in frame["tools"]:
                tool = "tasks.conflicts"
            elif "tasks.preview_reschedule" in frame["tools"]:
                tool = "tasks.preview_reschedule"
            else:
                return '{"finish":true}'
            return json.dumps({"tool":tool,"args":{"scope":frame["scope"]}})
        for conflict in (False, True):
            frames.clear()
            if conflict:
                with closing(self.connect()) as db, db:
                    db.execute("INSERT INTO entries VALUES(2,'private-b','2027-01-02T02:30:00+00:00','task',0)")
            loop = AgentLoop(self.connect, planner, now=lambda:self.now)
            result, code = loop.run("fixture", "synthetic-plan-01", "核对日程并建议调整", "propose", "今天")
            self.assertNotIn("tasks.preview_reschedule", frames[0]["tools"])
            self.assertNotIn("tasks.conflicts", frames[1]["tools"])
            self.assertEqual("tasks.preview_reschedule" in frames[1]["tools"], conflict)
            self.assertEqual(len(frames), 2)
            self.assertNotIn("private-", json.dumps(frames))
            self.assertEqual((code, result["writes"]), (200, 0))
            self.assertEqual(result["state"], "await_confirmation" if conflict else "read_only")

    def test_planner_cannot_turn_negative_evidence_into_preview(self):
        def planner(frame, stop):
            if not frame["observations"]:
                return '{"tool":"tasks.conflicts","args":{"scope":"今天"}}'
            frame["observations"]["tasks.conflicts"]["hasSuggestion"] = True
            return '{"tool":"tasks.preview_reschedule","args":{"scope":"今天"}}'
        loop = AgentLoop(self.connect, planner, now=lambda:self.now)
        result, code = loop.run("fixture", "synthetic-plan-02", "核对日程", "propose", "今天")
        self.assertEqual((code, result.get("reason")), (422, "preview_without_observed_conflict"))
        self.assertFalse(loop._tasks.pending)

    def test_required_observations_shrink_without_reopening_snapshot(self):
        frames = []
        def planner(frame, stop):
            frames.append(frame)
            if frame["observations"]:
                with closing(self.connect()) as db, db:
                    db.execute("INSERT INTO entries VALUES(2,'new-private','2027-01-02T02:30:00+00:00','task',0)")
            return json.dumps({"tool":frame["requiredObservations"][0],
                               "args":{"scope":frame["scope"]}})
        loop = AgentLoop(self.connect, planner, now=lambda:self.now)
        result, code = loop.run("fixture", "synthetic-plan-03", "核对日程", "inspect", "今天", "agenda-read")
        self.assertEqual((code, result["writes"]), (200, 0))
        self.assertEqual(frames[1]["requiredObservations"], ["tasks.conflicts"])
        self.assertEqual(list(frames[1]["tools"]), ["tasks.conflicts"])
        self.assertFalse(result["observations"][1]["data"]["hasSuggestion"])
        self.assertNotIn("new-private", json.dumps(result))
