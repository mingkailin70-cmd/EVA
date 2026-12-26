from contextlib import closing
from datetime import datetime, timedelta
from unittest import TestCase

import life
import proactive
import profile_local
import memory_origin
from plan_review_port import PlanReviewPort, NAME
from tool_run import ToolRun
from tests import test_move_lifecycle


class PlanPort(TestCase):
    def setUp(self):
        self.fixture = test_move_lifecycle.MoveLifecycle()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.connect = self.fixture.connect
        self.now = self.fixture.now
        self.fixture.goal(1, self.now + timedelta(minutes=20), None)
        self.fixture.goal(2, self.now + timedelta(minutes=20))
        with closing(self.connect()) as db, db:
            proactive.initialize(db)
            profile_local.initialize(db)
            memory_origin.initialize(db)
            proactive.configure(db, True)
        proactive.collect(self.connect, self.now)
        self.allowed = True
        self.tick = 0

    def current(self, owner, session, task):
        return self.allowed and (owner, session, task) == ('fixture', 'a', 'task')

    def port(self, owner='fixture', session='a', task='task'):
        return PlanReviewPort(self.connect, owner, session, task, self.current,
                              goal_id=1, now=self.now, clock=lambda: self.tick)

    def test_read_review_preserves_database(self):
        before = self.fixture.query('SELECT * FROM entries ORDER BY id')
        port = self.port(); run = ToolRun(port.steps(), port.steps(), port.guard)
        self.assertEqual(run.plan([NAME]), [NAME]); run.dispatch([NAME])
        result = port.host_review(run.results)
        self.assertEqual(result['writes'], 0)
        self.assertEqual(result['goal_draft']['id'], 1)
        self.assertEqual(result['daily']['focus'][0]['kind'], 'conflict')
        self.assertTrue(result['proactive']['cards'])
        self.assertEqual(before, self.fixture.query('SELECT * FROM entries ORDER BY id'))
        self.assertEqual(len(result['sha256']), 64)

    def test_scope_and_revision(self):
        with self.assertRaises(PermissionError): self.port(task='other')
        port = self.port(); run = ToolRun(port.steps(), port.steps(), port.guard)
        run.dispatch([NAME]); self.fixture.write('DELETE FROM memory_access WHERE session=?',('a',))
        self.fixture.write('INSERT INTO memory_access VALUES(?)',('a',))
        with self.assertRaises(PermissionError): port.host_review(run.results)

    def test_dismiss_and_expiry(self):
        port = self.port(); run = ToolRun(port.steps(), port.steps(), port.guard); run.dispatch([NAME])
        card = run.results[NAME]['proactive']['cards'][0]
        with closing(self.connect()) as db, db:
            self.assertTrue(proactive.dismiss(db, card['kind'], card['signature'], self.now))
        with self.assertRaises(PermissionError): port.host_review(run.results)
        port = self.port(); self.tick = 60
        with self.assertRaises(PermissionError): port.guard()
