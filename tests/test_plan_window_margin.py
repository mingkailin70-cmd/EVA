from contextlib import closing
from datetime import timedelta
from unittest import TestCase

import day_plan
import life
from tests import test_move_lifecycle


class PlanWindowMargin(TestCase):
    def setUp(self):
        self.f = test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.now = self.f.now.replace(hour=10, minute=1)
        self.f.goal(1, None)

    def plan(self):
        with closing(self.f.connect()) as db:
            return day_plan.plan(db, 'a', self.now)

    def test_recent_task_preserves_trailing_margin(self):
        self.f.goal(2, self.now - timedelta(seconds=1))
        before = self.f.snapshot()
        result = self.plan()
        self.assertTrue(any(s['title'].startswith('10:16') for s in result['steps']), result)
        self.assertFalse(any(f['kind']=='next' for f in result['focus']))
        self.assertEqual(before, self.f.snapshot())

    def test_future_seconds_round_up_not_down(self):
        self.f.goal(2, self.now + timedelta(seconds=59))
        result = self.plan()
        self.assertTrue(any(s['title'].startswith('10:17') for s in result['steps']), result)

    def test_recent_recurring_delivery_preserves_margin(self):
        with closing(self.f.connect()) as db, db:
            life.change(db, dict(kind='reminder', label='Synthetic recurring', cadence='daily',
                                  clock='10:00', quiet=False), self.now-timedelta(days=1))
        result = self.plan()
        self.assertTrue(any(s['title'].startswith('10:15') for s in result['steps']), result)
        self.assertFalse(any(f['kind']=='next' for f in result['focus']))
