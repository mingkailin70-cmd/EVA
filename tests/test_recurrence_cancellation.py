from contextlib import closing
from datetime import timedelta
import unittest

import desktop_alert
import life
import reminders
from tests import test_move_lifecycle


class RecurrenceCancellation(unittest.TestCase):
    def setUp(self):
        self.f=test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.connect=self.f.connect
        self.now=self.f.now
        with closing(self.connect()) as db,db:
            desktop_alert.configure(db,True,self.now-timedelta(days=2))

    def rule(self, clock='08:00', created=None):
        with closing(self.connect()) as db,db:
            return life.change(db,dict(kind='reminder',label='synthetic cycle',clock=clock,cadence='daily',quiet=True),
                               created or self.now-timedelta(days=1))['id']

    def cancel(self,rid):
        with closing(self.connect()) as db,db:
            return life.change(db,dict(action='remove',id=rid),self.now)['ok']

    def test_removed_rule_not_pending_or_claimed(self):
        rid=self.rule()
        life.collect(self.connect,self.now)
        old=reminders.pending(self.connect)[0]
        self.assertTrue(self.cancel(rid))
        self.assertFalse(self.cancel(rid))
        self.assertEqual(reminders.pending(self.connect),[])
        self.assertFalse(desktop_alert.claim(self.connect,self.now))
        self.assertFalse(reminders.acknowledge(self.connect,old['id'],old['due']))
        self.assertEqual(len(self.f.query('SELECT * FROM life_inbox')),1)
        self.assertEqual(self.f.query('SELECT * FROM desktop_sent'),[])

    def test_preexisting_orphan_and_active_rule(self):
        stale=self.rule()
        life.collect(self.connect,self.now)
        old=reminders.pending(self.connect)[0]
        self.assertTrue(self.cancel(stale))
        active=self.rule(created=self.now+timedelta(minutes=1))
        self.now+=timedelta(days=1)
        life.collect(self.connect,self.now)
        life.collect(self.connect,self.now)
        visible=reminders.pending(self.connect)
        self.assertEqual(len(visible),1)
        self.assertNotEqual(old['id'],visible[0]['id'])
        self.assertTrue(desktop_alert.claim(self.connect,self.now))
        self.assertFalse(desktop_alert.claim(self.connect,self.now))
        self.assertEqual(len(self.f.query('SELECT * FROM desktop_sent')),1)

    def test_live_ack_single_use(self):
        self.rule()
        life.collect(self.connect,self.now)
        row=reminders.pending(self.connect)[0]
        self.assertTrue(reminders.acknowledge(self.connect,row['id'],row['due']))
        self.assertFalse(reminders.acknowledge(self.connect,row['id'],row['due']))
        life.collect(self.connect,self.now)
        self.assertEqual(reminders.pending(self.connect),[])

    def test_quiet_midnight_cancelled_after_delivery(self):
        evening=self.now.replace(hour=23)
        rid=self.rule('23:00',created=evening-timedelta(hours=1))
        life.collect(self.connect,evening)
        self.assertEqual(reminders.pending(self.connect),[])
        morning=(evening+timedelta(days=1)).replace(hour=7)
        life.collect(self.connect,morning)
        life.collect(self.connect,morning)
        self.assertEqual(len(reminders.pending(self.connect)),1)
        self.assertTrue(self.cancel(rid))
        self.assertFalse(desktop_alert.claim(self.connect,morning))
        self.assertEqual(reminders.pending(self.connect),[])
        self.assertEqual(len(self.f.query('SELECT * FROM life_inbox')),1)
