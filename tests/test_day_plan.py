from contextlib import closing
from datetime import timedelta
from unittest import TestCase

import day_plan
import goal_watch
import life
import proactive
from tests import test_move_lifecycle


class WatchedAction(TestCase):
    def setUp(self):
        self.fixture = f = test_move_lifecycle.MoveLifecycle()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.now = f.now
        self.first, self.second = f.goal(7, None, self.now - timedelta(hours=1))
        with closing(f.connect()) as db, db:
            proactive.initialize(db)
            for n, eid in enumerate((self.first, self.second), 1):
                db.execute("UPDATE entries SET content=? WHERE id=?",
                           (f"synthetic-goal-7 · 第{n}/2步：合成事项{n}", eid))
            goal_watch.change(db, dict(action="watch_start", id=7, revision=None), self.now)

    def text(self, owner="a", now=None):
        with closing(self.fixture.connect()) as db:
            db.execute("PRAGMA query_only=ON")
            return life.plan_text(day_plan.plan(db, owner, now or self.now))

    def test_refresh_uses_live_steps_and_preserves_order(self):
        before = self.fixture.snapshot()
        answer = self.text()
        self.assertIn(f"跟进目标 #7 · 待办 #{self.first}", answer)
        self.assertIn("还没定时间", answer)
        self.assertEqual(before, self.fixture.snapshot())
        self.fixture.write("UPDATE entries SET done=1 WHERE id=?", (self.first,))
        answer = self.text()
        self.assertIn(f"跟进目标 #7 · 待办 #{self.second}", answer)
        self.assertIn("是否已完成或需要改期", answer)
        self.fixture.write("UPDATE entries SET done=1 WHERE id=?", (self.second,))
        self.assertNotIn("跟进目标", self.text())

    def test_scope_expiry_and_project_boundary(self):
        self.assertNotIn("跟进目标", self.text("unauthorized"))
        self.assertNotIn("跟进目标", self.text(now=self.now+timedelta(days=7)))
        self.fixture.write("CREATE TABLE IF NOT EXISTS goal_projects(goal_id INTEGER)")
        self.fixture.write("INSERT INTO goal_projects(goal_id) VALUES(7)")
        self.assertNotIn("跟进目标", self.text())
