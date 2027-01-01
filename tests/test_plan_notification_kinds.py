from contextlib import closing
from unittest import TestCase
from datetime import timedelta
import day_plan
import life
import proactive
from tests import test_move_lifecycle

class PlanNotificationKinds(TestCase):
    def setUp(self):
        self.f = f = test_move_lifecycle.MoveLifecycle()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.now = f.now.replace(hour=19, minute=0, second=0)
        self.task, = f.goal(1, self.now+timedelta(minutes=30))
        with closing(f.connect()) as db, db:
            proactive.initialize(db)

    def add_rule(self, kind, clock):
        with closing(self.f.connect()) as db, db:
            return life.change(db, dict(kind=kind, label='synthetic-'+kind,
                cadence='daily',clock=clock,quiet=False),
                self.now-timedelta(days=1))['id']

    def read(self):
        with closing(self.f.connect()) as db:
            db.execute("PRAGMA query_only=ON")
            return life.briefing(db, self.now), day_plan.plan(db, 'a', self.now)

    def test_generated_brief_is_not_an_agenda_conflict(self):
        self.add_rule('brief','19:15')
        self.add_rule('evening','19:30')
        self.add_rule('plan','19:20')
        before=self.f.snapshot()
        brief, daily=self.read()
        self.assertEqual(brief['conflicts'], [])
        focus=daily['focus']
        self.assertEqual(focus[0]['kind'],'next')
        self.assertEqual(focus[0]['refs'],[{'kind':'task','id':self.task}])
        self.assertFalse(any(c['kind']=='conflict' for c in focus),focus)
        self.assertEqual(before,self.f.snapshot())

    def test_real_recurring_reminder_still_conflicts_and_removal_updates_plan(self):
        self.add_rule('evening','19:30')
        rule=self.add_rule('reminder','19:30')
        brief,daily=self.read()
        self.assertEqual(len(brief['conflicts']),1)
        card=next(c for c in daily['focus'] if c['kind']=='conflict')
        self.assertEqual(card['sourceCount'],2)
        self.assertEqual(card['refs'],[{'kind':'task','id':self.task},{'kind':'rule','id':rule}])
        with closing(self.f.connect()) as db,db:
            self.assertTrue(life.change(db,{'action':'remove','id':rule},self.now)['ok'])
        brief,daily=self.read()
        self.assertEqual(brief['conflicts'],[])
        self.assertFalse(any(c['kind']=='conflict' for c in daily['focus']))
