from contextlib import closing
from datetime import datetime, timedelta, timezone
from tests import test_task_loop
from unittest import TestCase
import life


class PeriodicConflict(TestCase):
    def setUp(self):
        f=self.fixture=test_task_loop.MoveRecovery()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.now,self.connect,self.loop=f.now,f.connect,f.loop
        with closing(self.connect()) as db, db:
            life.initialize(db)
            # 09:00(BJ) + 1 小时 = 10:00，另一条用本地时区存储。
            db.execute("UPDATE entries SET due=? WHERE id=2",
                       ((self.now+timedelta(hours=1)).astimezone(life.BJ).isoformat(),))
        self.add_rule("占用15", "10:15")

    def add_rule(self, title, at):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO life_rules(kind,label,cadence,clock,quiet,created) VALUES ('reminder',?,'daily',?,0,?)",
                       (title,at,(self.now-timedelta(days=1)).isoformat()))

    def read_due(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT due FROM entries WHERE id=2").fetchone()[0]

    def test_periodic_target_is_skipped_and_new_rule_invalidates_old_preview(self):
        before = self.read_due()
        view = self.loop.review("owner","今天")
        self.assertEqual((view["together"],view["newTime"]),(2,"06-01 10:30"))
        self.add_rule("新占用30","10:30")
        v, status=self.loop.decide("owner",view["proposal"],"confirm")
        self.assertEqual(status,409)
        self.assertEqual(self.read_due(),before)
        fresh=v["review"]
        self.assertEqual(fresh["newTime"],"06-01 10:45")
        result,status=self.loop.decide("owner",fresh["proposal"],"confirm")
        self.assertEqual((status,result["state"]),(200,"verified"))
        self.assertEqual(datetime.fromisoformat(self.read_due()).astimezone(life.BJ).strftime("%H:%M"),"10:45")
        self.assertEqual(self.loop.decide("owner",fresh["proposal"],"status")[0]["state"],"already_verified")

    def test_agent_snapshot_normalizes_offsets_and_uses_periodic_slots(self):
        from agent_loop import ToolRegistry
        tools = ToolRegistry(self.loop,self.connect,lambda:self.now)
        model, display = tools._agenda_views("今天")["tasks.conflicts"]
        self.assertEqual(display["sourceCount"],2)
        self.assertEqual({r["id"] for r in display["sources"]},{1,2})
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM entries WHERE id!=2")
        self.add_rule("private-recurring", "10:00")
        model, display = tools._agenda_views("今天")["tasks.conflicts"]
        self.assertTrue(model["hasSuggestion"])
        self.assertEqual(display["periodicCount"],1)
        self.assertEqual(display["sourceCount"],1)
        self.assertNotIn("private-recurring",str((model,display)))

    def test_mixed_single_task_and_periodic_conflict(self):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE entries SET done=1 WHERE id=1")
        self.add_rule("同一时点","10:00")
        v=self.loop.review("owner","今天")
        self.assertEqual((v["together"],v["other"],v["newTime"]),(2,"周期 · 同一时点","06-01 10:30"))
        before=self.read_due()
        self.assertEqual(self.loop.decide("other",v["proposal"],"confirm")[1],409)
        self.assertEqual(self.loop.decide("owner",v["proposal"],"dismiss")[0]["state"],"dismissed")
        self.assertEqual(self.read_due(),before)
