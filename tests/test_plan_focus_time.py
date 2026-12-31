from contextlib import closing
from datetime import timedelta, timezone
from unittest import TestCase

import life
import day_plan
import proactive
from plan_review_port import PlanReviewPort, NAME, host_note
from tool_run import ToolRun
from tests import test_move_lifecycle


class PlanFocusTime(TestCase):
    def setUp(self):
        self.f=test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.connect=self.f.connect
        self.now=self.f.now.replace(hour=20)
        self.first=self.f.goal(1,self.now+timedelta(hours=1))[0]
        self.second=self.f.goal(2,(self.now+timedelta(hours=1)).astimezone(timezone.utc))[0]
        self.late=self.f.goal(3,self.now-timedelta(hours=2))[0]
        self.tomorrow=self.f.goal(4,self.now+timedelta(days=1,hours=3))[0]
        with closing(self.connect()) as db,db:proactive.initialize(db)

    def test_day_boundary_and_collision_refs(self):
        with closing(self.connect()) as db:
            brief=life.briefing(db,self.now)
            day=day_plan.plan(db,'a',self.now)
        self.assertEqual(len(brief['today']),2)
        self.assertEqual(len(brief['late']),1)
        self.assertEqual(len(brief['tomorrow']),1)
        self.assertEqual(len(brief['conflicts']),1)
        conflict=next(f for f in day['focus'] if f['kind']=='conflict')
        self.assertEqual({r['id'] for r in conflict['refs']},{self.first,self.second})
        late=next(f for f in day['focus'] if f['kind']=='overdue')
        self.assertEqual(late['refs'],[{'kind':'task','id':self.late}])

    def test_utc_and_local_forms_same_order_and_goal_refs(self):
        def result():
            with closing(self.connect()) as db:
                return day_plan.plan(db,'a',self.now)
        before=result()
        conflict=next(f for f in before['focus'] if f['kind']=='conflict')
        self.assertEqual({x['goal_id'] for x in conflict['goalRefs']},{1,2})
        self.assertEqual({x['task_id'] for x in conflict['goalRefs']},{self.first,self.second})
        # Converting same instants to UTC should not change suggestions.
        with closing(self.connect()) as db,db:
            from datetime import datetime
            for r in db.execute('SELECT id,due FROM entries').fetchall():
                db.execute('UPDATE entries SET due=? WHERE id=?',
                    (datetime.fromisoformat(r['due']).astimezone(timezone.utc).isoformat(),r['id']))
        self.assertEqual(before,result())

    def test_revocation_removes_goal_links_without_hiding_conflict(self):
        self.f.write("DELETE FROM memory_access WHERE session='a'")
        with closing(self.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            def links(owner):
                plan = day_plan.plan(db, owner, self.now)
                card = next(c for c in plan['focus'] if c['kind']=='conflict')
                self.assertEqual(card['sourceCount'], 2)
                return [g['goal_id'] for g in card['goalRefs']]
            self.assertEqual(links('a'), [])
            self.assertEqual(links('b'), [1, 2])

    def test_project_goal_excluded_from_personal_conflict_and_host_note(self):
        self.f.write("CREATE TABLE goal_projects(goal_id INTEGER)")
        self.f.write("INSERT INTO goal_projects VALUES(1)")
        scope = lambda *args: args == ('a','a','fixture')
        port = PlanReviewPort(self.connect,'a','a','fixture',scope,now=self.now)
        run = ToolRun(port.steps(),port.steps(),port.guard)
        run.dispatch([NAME])
        review = port.host_review(run.results)
        card = next(c for c in review['daily']['focus'] if c['kind']=='conflict')
        self.assertEqual([g['goal_id'] for g in card['goalRefs']], [2])
        self.assertEqual(card['sourceCount'], 2)
        self.assertNotIn('synthetic-goal-1', host_note(review))
        self.assertIn('synthetic-goal-2', host_note(review))

    def test_port_authorized_preserves_entries_and_fences(self):
        scope=lambda *args:args==('a','a','fixture')
        port=PlanReviewPort(self.connect,'a','a','fixture',scope,now=self.now)
        before=self.f.snapshot()
        run=ToolRun(port.steps(),port.steps(),port.guard);run.dispatch([NAME])
        result=port.host_review(run.results)
        self.assertEqual(self.f.snapshot(),before)
        focus=next(f for f in result['daily']['focus'] if f['kind']=='conflict')
        self.assertEqual({x['goal_id'] for x in focus['goalRefs']},{1,2})
        note=host_note(result)
        self.assertIn('synthetic-goal-1',note)
        self.assertIn('synthetic-goal-2',note)
        self.f.write('UPDATE entries SET done=1 WHERE id=?',(self.first,))
        with self.assertRaises(PermissionError):port.host_review(run.results)

    def test_incomplete_goal_link_omitted_until_repaired(self):
        def links():
            with closing(self.connect()) as db:
                db.execute("PRAGMA query_only=ON")
                plan = day_plan.plan(db, "a", self.now)
                card = next(c for c in plan["focus"] if c["kind"] == "conflict")
                self.assertEqual(card["sourceCount"], 2)
                return [g["goal_id"] for g in card["goalRefs"]]
        self.f.write("UPDATE goals SET total=2 WHERE id=1")
        self.assertEqual(links(), [2])
        self.f.write("UPDATE goals SET total='invalid' WHERE id=1")
        self.assertEqual(links(), [2])
        self.f.write("UPDATE goals SET total=1 WHERE id=1")
        self.assertEqual(links(), [1, 2])
