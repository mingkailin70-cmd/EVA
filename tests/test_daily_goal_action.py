from contextlib import closing
from datetime import timedelta
from unittest import TestCase

import daily_goal_action
import goal_watch
import proactive
from plan_review_port import PlanReviewPort, NAME
from tests import test_move_lifecycle


class DailyGoalAction(TestCase):
    def setUp(self):
        f=self.fixture=test_move_lifecycle.MoveLifecycle()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.now=f.now
        self.one,self.two=f.goal(7, None, self.now-timedelta(hours=1))
        with closing(f.connect()) as db, db:
            proactive.initialize(db)
            goal_watch.change(db, dict(action="watch_start",id=7,revision=None),self.now)
        self.allowed=True

    def port(self):
        p=PlanReviewPort(self.fixture.connect,"owner","a","task",
            lambda *args:self.allowed,now=self.now)
        return p,{NAME:p.steps()[NAME][1]()}

    def test_real_existing_confirmation_cancel_and_readback(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        offer=daily_goal_action.prepare(p,r,7,self.now)
        self.assertEqual((offer["state"],offer["writes"]),("awaiting_confirmation",0))
        self.assertEqual(before,self.fixture.snapshot())
        token=offer["preview"]["token"]
        self.assertTrue(self.fixture.cancel(token)["cancelled"])
        with self.assertRaises(ValueError):
            self.fixture.confirm(token)
        self.assertEqual(before,self.fixture.snapshot())
        offer=daily_goal_action.prepare(p,r,7,self.now)
        self.assertTrue(self.fixture.confirm(offer["preview"]["token"])["ok"])
        for item in offer["preview"]["items"]:
            self.assertEqual(self.fixture.query("SELECT due FROM entries WHERE id="+str(item["id"])),[(item["due"],)])

    def test_other_goal_and_changed_snapshot_blocked(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        with self.assertRaises(PermissionError):
            daily_goal_action.prepare(p,r,8,self.now)
        self.assertEqual(before,self.fixture.snapshot())
        self.fixture.write("UPDATE entries SET done=1 WHERE id=?",(self.one,))
        with self.assertRaises(PermissionError):
            daily_goal_action.prepare(p,r,7,self.now)
        p,r=self.port()
        self.allowed=False
        with self.assertRaises(PermissionError):
            daily_goal_action.prepare(p,r,7,self.now)

    def test_second_preview_revokes_first(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        old=daily_goal_action.prepare(p,r,7,self.now)["preview"]["token"]
        new=daily_goal_action.prepare(p,r,7,self.now)["preview"]["token"]
        self.assertNotEqual(old,new)
        with self.assertRaises(ValueError):
            self.fixture.confirm(old)
        self.assertEqual(before,self.fixture.snapshot())
        self.assertTrue(self.fixture.cancel(new)["cancelled"])

    def test_confirm_rejects_revoked_host_even_with_valid_session(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        token=daily_goal_action.prepare(p,r,7,self.now)["preview"]["token"]
        self.allowed=False
        with self.assertRaises(ValueError):
            self.fixture.confirm(token)
        self.assertEqual(before,self.fixture.snapshot())
        self.allowed=True
        with self.assertRaises(ValueError):
            self.fixture.confirm(token)

    def test_confirm_rejects_expired_host(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        token=daily_goal_action.prepare(p,r,7,self.now)["preview"]["token"]
        p.end=p.clock()
        with self.assertRaises(ValueError):
            self.fixture.confirm(token)
        self.assertEqual(before,self.fixture.snapshot())

    def test_confirm_rejects_new_project_binding(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        token=daily_goal_action.prepare(p,r,7,self.now)["preview"]["token"]
        self.fixture.write("CREATE TABLE goal_projects(goal_id INTEGER)")
        self.fixture.write("INSERT INTO goal_projects VALUES(7)")
        with self.assertRaises(ValueError):
            self.fixture.confirm(token)
        self.assertEqual(before,self.fixture.snapshot())
    def test_revocation_during_commit_rolls_back(self):
        p,r=self.port()
        before=self.fixture.snapshot()
        token=daily_goal_action.prepare(p,r,7,self.now)["preview"]["token"]
        checks=iter((True,False))
        p.current=lambda *args:next(checks)
        with self.assertRaises(ValueError):
            self.fixture.confirm(token)
        self.assertEqual(before,self.fixture.snapshot())
