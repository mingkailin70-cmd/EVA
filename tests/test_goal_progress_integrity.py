from contextlib import closing
from datetime import timedelta
from unittest import TestCase

import goal_progress
import goals_local
import life
from tests import test_move_lifecycle


class GoalIntegrity(TestCase):
    def setUp(self):
        self.f=test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.now=self.f.now

    def review(self):
        with closing(self.f.connect()) as db:
            before=db.total_changes
            value=goal_progress.progress(db,self.now)
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.total_changes,before)
            return value

    def test_missing_link_cannot_shrink_denominator_to_completion(self):
        ids=self.f.goal(1,(None,1),None)
        self.f.write('DELETE FROM entries WHERE id=?',(ids[1],))
        before=self.f.snapshot()
        text=self.review()
        self.assertIn('\u5f85\u6838',text)
        self.assertNotIn('1/1',text)
        self.assertFalse(any(x.startswith('\u5168\u90e8\u5b8c\u6210') for x in text.splitlines()))
        self.assertEqual(self.f.snapshot(),before)

    def test_missing_all_and_healthy_goal_not_globally_complete(self):
        ids=self.f.goal(1,None)
        self.f.write('DELETE FROM goal_steps WHERE entry_id=?',(ids[0],))
        self.f.goal(2,(None,1))
        text=self.review()
        self.assertIn('\u5f85\u6838',text)
        self.assertIn('1/1',text)
        self.assertFalse(any(x.startswith('\u5168\u90e8\u5b8c\u6210') for x in text.splitlines()))

    def test_stopped_excluded_and_completed_history_retained(self):
        ids=self.f.goal(1,(self.now,1),None)
        self.f.goal(2,(self.now,1),self.now-timedelta(hours=1),None)
        with closing(self.f.connect()) as db,db:
            actual=self.now.astimezone(life.UTC).strftime('%Y-%m-%d %H:%M:%S')
            db.execute('INSERT INTO task_finished VALUES(?,?)',(ids[0],actual))
            goals_local.change(db,{'action':'stop','id':1},self.now)
            self.assertEqual(len(life.briefing(db,self.now)['completed']),1)
        text=self.review()
        self.assertNotIn('synthetic-goal-1',text)
        self.assertIn('1/3',text)
        self.assertIn('\u903e\u671f',text)
        self.assertIn('\u672a\u5b9a\u65f6\u95f4',text)
        self.assertNotIn('\u5f85\u6838',text)

    def test_invalid_due_and_stale_source_are_flagged_without_guess(self):
        ids=self.f.goal(1,None)
        self.f.write("UPDATE entries SET due='invalid-fixture' WHERE id=?",(ids[0],))
        text=self.review()
        self.assertIn('\u5f85\u6838',text)
        self.assertFalse(any(x.startswith('\u5168\u90e8\u5b8c\u6210') for x in text.splitlines()))

    def test_port_host_warning_and_revision_fence(self):
        from plan_review_port import PlanReviewPort, NAME
        from tool_run import ToolRun
        import proactive
        ids=self.f.goal(1,(None,1),None)
        self.f.write('DELETE FROM goal_steps WHERE entry_id=?',(ids[-1],))
        with closing(self.f.connect()) as db,db:proactive.initialize(db)
        port=PlanReviewPort(self.f.connect,'a','a','fixture',
                           lambda *a:a==('a','a','fixture'),now=self.now)
        run=ToolRun(port.steps(),port.steps(),port.guard);run.dispatch([NAME])
        snapshot=port.host_review(run.results)
        self.assertIn('待核',snapshot['progress'])
        self.assertEqual(snapshot['writes'],0)
        self.f.write('INSERT INTO goal_steps VALUES(1,?)',(ids[-1],))
        with self.assertRaises(PermissionError):port.host_review(run.results)

    def test_existing_complete_and_transaction_unchanged(self):
        self.f.goal(1,(None,1),(self.now,1))
        with closing(self.f.connect()) as db:
            db.execute('BEGIN')
            value=goal_progress.progress(db,self.now)
            self.assertTrue(db.in_transaction)
            self.assertIn('2/2',value)
            self.assertTrue(any(x.startswith('全部完成') for x in value.splitlines()))
            self.assertNotIn('待核',value)
            db.rollback()
