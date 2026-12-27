from contextlib import closing
from datetime import timedelta
import unittest

from tests.test_proactive_rotation import ConflictRotation
import proactive


class CompleteMembership(unittest.TestCase):
    def setUp(self):
        self.f = ConflictRotation()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def card(self, kind):
        return next((c for c in self.f.tick()['cards'] if c['kind']==kind),None)

    def add(self, due, title='replacement'):
        with closing(self.f.connect()) as db, db:
            return db.execute("INSERT INTO entries(kind,content,due) VALUES('task',?,?)", (title,due)).lastrowid

    def check_hidden(self, kind, due):
        ids=[self.add(due,f'old-{i}') for i in range(4)]
        old=self.card(kind)
        self.assertEqual(old['count'],4)
        self.assertTrue(self.f.ack(old,kind))
        self.assertIsNone(self.card(kind))
        self.f.update("UPDATE entries SET done=1 WHERE id=?",(ids[-1],))
        self.add(due)
        self.assertFalse(self.f.ack(old,kind))
        new=self.card(kind)
        self.assertIsNotNone(new)
        self.assertEqual(new['count'],4)
        self.assertEqual(new['sources'],old['sources'])
        self.assertNotEqual(new['signature'],old['signature'])
        self.assertTrue(self.f.ack(new,kind))
        self.assertIsNone(self.card(kind))

    def test_overdue_hidden_member_change(self):
        self.check_hidden('overdue',(self.f.now-timedelta(hours=1)).isoformat())

    def test_undated_hidden_member_change(self):
        self.check_hidden('unscheduled',None)

    def test_quiet_defers_new_membership_as_before(self):
        ids=[self.add(None,f'old-{i}') for i in range(4)]
        card=self.card('unscheduled')
        self.assertTrue(self.f.ack(card,'unscheduled'))
        self.f.now=self.f.now.replace(hour=6)
        self.f.update("UPDATE entries SET done=1 WHERE id=?",(ids[-1],))
        self.add(None)
        self.assertEqual(self.f.tick()['cards'],[])
        self.f.now=self.f.now.replace(hour=8)
        new=self.card('unscheduled')
        self.assertIsNotNone(new)
        self.assertNotEqual(new['signature'],card['signature'])
        self.assertTrue(self.f.ack(new,'unscheduled'))
        self.assertIsNone(self.card('unscheduled'))
        for table in ('reminder_inbox','life_inbox','desktop_sent'):
            self.assertEqual(self.f.get('SELECT * FROM '+table),[])

    def test_small_receipt_unchanged(self):
        self.add(None)
        with closing(self.f.connect()) as db, db:
            rows=[dict(r) for r in db.execute("SELECT id,content,due,created FROM entries")]
            legacy=proactive._digest(['unscheduled',1,rows])
            db.execute("INSERT INTO proactive_cards VALUES('unscheduled',?,?,1)",(legacy,self.f.now.isoformat()))
        self.assertIsNone(self.card('unscheduled'))

    def test_stale_unacknowledged_receipt_refused(self):
        ids=[self.add(None,f'old-{i}') for i in range(4)]
        old=self.card('unscheduled')
        self.f.update("UPDATE entries SET done=1 WHERE id=?",(ids[-1],))
        self.add(None)
        self.assertFalse(self.f.ack(old,'unscheduled'))
        self.assertIsNotNone(self.card('unscheduled'))

    def test_legacy_large_receipt_refreshes_only_once(self):
        for i in range(4):self.add(None,f'old-{i}')
        with closing(self.f.connect()) as db, db:
            rows=[dict(r) for r in db.execute("SELECT id,content,due,created FROM entries ORDER BY id LIMIT 3")]
            legacy=proactive._digest(['unscheduled',4,rows])
            db.execute("INSERT INTO proactive_cards VALUES('unscheduled',?,?,1)",(legacy,self.f.now.isoformat()))
        new=self.card('unscheduled')
        self.assertIsNotNone(new)
        self.assertNotEqual(new['signature'],legacy)
        self.assertTrue(self.f.ack(new,'unscheduled'))
        self.assertIsNone(self.card('unscheduled'))
