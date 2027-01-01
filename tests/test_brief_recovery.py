from contextlib import closing
from datetime import timedelta
from unittest import TestCase

import life
import proactive
from tests import test_move_lifecycle


class BriefRecovery(TestCase):
    def setUp(self):
        self.f = f = test_move_lifecycle.MoveLifecycle()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.morning = f.now.replace(hour=7)
        created = self.morning - timedelta(days=2)
        with closing(f.connect()) as db, db:
            proactive.initialize(db)
            proactive.configure(db, True)
            for kind, clock in (("reminder","23:00"), ("brief","06:00"), ("plan","06:15")):
                life.change(db, dict(kind=kind, clock=clock, cadence="daily",
                                     quiet=True, label="synthetic"), created)
            db.execute("INSERT INTO entries(kind,content) VALUES('task','synthetic-open')")

    def test_one_invalid_rule_cannot_stop_quiet_recovery(self):
        f = self.f
        bad = f.write("""INSERT INTO life_rules(kind,label,cadence,clock,quiet,created)
                         VALUES('reminder','invalid-private','daily','06:30',1,'invalid')""")
        life.collect(f.connect, self.morning-timedelta(seconds=1))
        self.assertEqual(f.query("SELECT id FROM life_inbox"), [])
        for _ in range(2):
            life.collect(f.connect, self.morning+timedelta(minutes=20))
            proactive.collect(f.connect, self.morning+timedelta(minutes=20))
        rows = dict(f.query("""SELECT kind,content FROM life_inbox i
                             JOIN life_rules r ON i.rule_id=r.id"""))
        self.assertEqual(set(rows), {"reminder","brief","plan"})
        self.assertEqual(len(f.query("SELECT id FROM life_inbox")), 3)
        for kind in ("brief","plan"):
            self.assertIn("周期计划", rows[kind])
            self.assertNotIn("invalid-private", rows[kind])
        self.assertNotIn("这段时间未见", rows["plan"])
        f.write("UPDATE life_rules SET created=? WHERE id=?",
                ((self.morning-timedelta(days=2)).isoformat(),bad))
        life.collect(f.connect, self.morning+timedelta(minutes=21))
        self.assertEqual(len(f.query("SELECT id FROM life_inbox")), 4)

    def test_bad_cadence_is_visible_for_repair_without_breaking_day_plan(self):
        f = self.f
        f.write("UPDATE life_rules SET cadence='not-supported' WHERE kind='reminder'")
        with closing(f.connect()) as db:
            db.execute("PRAGMA query_only=ON")
            dashboard = life.dashboard(db, self.morning)
            self.assertEqual(dashboard["invalidRules"], 1)
            invalid = [rule for rule in dashboard["rules"] if rule.get("invalid")]
            self.assertEqual(len(invalid), 1)
            self.assertIsNone(invalid[0]["next"])
        life.collect(f.connect, self.morning)
        self.assertEqual(len(f.query("SELECT id FROM life_inbox")), 2)
