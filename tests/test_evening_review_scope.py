from contextlib import closing
from datetime import timedelta
from unittest import TestCase

import life, proactive
from plan_review_port import PlanReviewPort, NAME, host_note
from tool_run import ToolRun
from tests import test_move_lifecycle


class EveningScope(TestCase):
    def setUp(self):
        self.f=test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.now=self.f.now
        start=self.now.replace(hour=0,minute=0,second=0,microsecond=0)
        with closing(self.f.connect()) as db,db:
            proactive.initialize(db)
            for label,at in [('SYNTHETIC_TODAY',start),('SYNTHETIC_YESTERDAY',start-timedelta(seconds=1)),
                             ('SYNTHETIC_TOMORROW',start+timedelta(days=1)),('SYNTHETIC_REOPENED',self.now)]:
                eid=db.execute("INSERT INTO entries(kind,content,done) VALUES('task',?,1)",(label,)).lastrowid
                db.execute("INSERT INTO task_finished VALUES(?,?)",
                           (eid,at.astimezone(life.UTC).strftime('%Y-%m-%d %H:%M:%S')))
                if label.endswith('REOPENED'):db.execute("UPDATE entries SET done=0 WHERE id=?",(eid,))

    def port(self,evening=False,session='a'):
        return PlanReviewPort(self.f.connect,session,session,'fixture',
                              lambda o,s,t:o==s==session and t=='fixture',
                              now=self.now,evening=evening)

    def run_port(self,p):
        r=ToolRun(p.steps(),p.steps(),p.guard)
        r.dispatch([NAME])
        return r

    def test_evening_explicit_uses_actual_completion_and_day_bounds(self):
        before=self.f.snapshot()
        normal=self.port()
        ordinary=normal.host_review(self.run_port(normal).results)
        self.assertNotIn('evening',ordinary)
        self.assertNotIn('SYNTHETIC_TODAY',host_note(ordinary))
        p=self.port(evening=True)
        result=p.host_review(self.run_port(p).results)
        self.assertIn('SYNTHETIC_TODAY',result['evening'])
        for label in ('SYNTHETIC_YESTERDAY','SYNTHETIC_TOMORROW','SYNTHETIC_REOPENED'):
            self.assertNotIn(label,result['evening'])
        self.assertIn(result['evening'],host_note(result))
        self.assertEqual(result['writes'],0)
        self.assertEqual(self.f.snapshot(),before)

    def test_completion_history_changes_before_disclosure_refused(self):
        p=self.port(evening=True)
        run=self.run_port(p)
        self.f.write("DELETE FROM task_finished WHERE entry_id IN (SELECT id FROM entries WHERE content='SYNTHETIC_TODAY')")
        # Direct history change need not increment schedule_version.
        with self.assertRaises(PermissionError):p.host_review(run.results)

    def test_revoke_and_invalid_mode(self):
        self.f.write("DELETE FROM memory_access WHERE session='b'")
        with self.assertRaises(PermissionError):self.port(evening=True,session='b')
        with self.assertRaises(ValueError):self.port(evening='true')
