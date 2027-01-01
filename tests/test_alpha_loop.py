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

    def test_failed_read_replans_once_without_replay_or_claiming_full_coverage(self):
        for failed, other in (("tasks.list", "tasks.conflicts"), ("tasks.conflicts", "tasks.list")):
            frames, attempts = [], []
            def connect():
                attempts.append(1)
                if len(attempts) == 1:
                    raise sqlite3.OperationalError("private-synthetic-path")
                return self.connect()
            def plan(frame, stop):
                frames.append(frame)
                name = failed if len(frames) == 1 else next(iter(frame["tools"]))
                return json.dumps({"tool":name, "args":{"scope":frame["scope"]}})
            loop = AgentLoop(connect, plan, now=lambda:self.now)
            result, code = loop.run("fixture", "readonly-recovery", "核对日程", "propose", "今天")
            self.assertEqual((code, result["state"], result["writes"]), (200, "read_incomplete", 0))
            self.assertEqual((len(frames), len(attempts)), (2, 2))
            self.assertEqual(list(frames[-1]["tools"]), [other])
            self.assertEqual(frames[-1]["observations"], {})
            self.assertEqual(frames[-1]["toolErrors"], [{"tool":failed,"state":"read_unavailable"}])
            self.assertEqual(result["toolErrors"], frames[-1]["toolErrors"])
            self.assertEqual([o["tool"] for o in result["observations"]], [other])
            self.assertNotIn("private-synthetic-path", str((result, frames)))
            self.assertFalse(loop._tasks.pending)

    def test_permission_denial_and_mandatory_reads_never_fall_back(self):
        from unittest.mock import Mock
        for error, goal in [(PermissionError(), "planner"), (sqlite3.OperationalError(), "agenda-read")]:
            plan = Mock(return_value='{"tool":"tasks.list","args":{"scope":"今天"}}')
            loop = AgentLoop(Mock(side_effect=error), plan, now=lambda:self.now)
            result, code = loop.run("fixture", "readonly-denied", "核对日程", "inspect", "今天", goal)
            self.assertEqual((code, result["writes"], plan.call_count), (503, 0, 1))

    def test_failure_does_not_grant_preview_or_another_attempt(self):
        from unittest.mock import Mock
        for tool in ("tasks.preview_reschedule","tasks.list"):
            plan = Mock(side_effect=['{"tool":"tasks.list","args":{"scope":"今天"}}',
                                     json.dumps({"tool":tool,"args":{"scope":"今天"}})])
            connect = Mock(side_effect=sqlite3.OperationalError())
            loop = AgentLoop(connect, plan, now=lambda:self.now)
            result, code = loop.run("fixture", "readonly-rejected", "核对日程", "propose", "今天")
            self.assertEqual((code, result.get("reason"), connect.call_count), (422,"tool_not_allowed",1))

    def test_empty_list_is_observed_data_not_a_read_failure(self):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM entries")
        def plan(frame, stop):
            self.assertNotIn("toolErrors", frame)
            if not frame["observations"]:
                return '{"tool":"tasks.list","args":{"scope":"今天"}}'
            self.assertEqual(frame["observations"]["tasks.list"]["listed"], 0)
            return '{"finish":true}'
        loop = AgentLoop(self.connect, plan, now=lambda:self.now)
        result, code = loop.run("fixture", "readonly-empty", "核对日程", "inspect", "今天")
        self.assertEqual((code, result["state"]), (200, "read_only"))

    def test_alternative_can_be_declined_and_two_failures_end_the_run(self):
        from unittest.mock import Mock
        for reply, attempts in [('{"finish":true}', 1),
                                ('{"tool":"tasks.conflicts","args":{"scope":"今天"}}', 2)]:
            plan = Mock(side_effect=['{"tool":"tasks.list","args":{"scope":"今天"}}', reply])
            connect = Mock(side_effect=sqlite3.OperationalError())
            loop = AgentLoop(connect, plan, now=lambda:self.now)
            result, code = loop.run("fixture", "readonly-end-01", "核对日程", "propose", "今天")
            self.assertEqual((code, result["state"], result["observations"]), (503, "unavailable", []))
            self.assertEqual(plan.call_args.args[0]["mode"], "inspect")
            self.assertEqual((plan.call_count, connect.call_count, len(result["toolErrors"])), (2, attempts, attempts))
