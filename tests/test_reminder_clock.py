from contextlib import closing
from datetime import datetime,timedelta
from unittest import TestCase
from unittest.mock import patch
import subprocess

import desktop_alert
import life
import reminders
from tests import test_move_lifecycle


class ReminderClock(TestCase):
    def setUp(self):
        self.f=test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.now=self.f.now.replace(hour=9,minute=1)
        self.connect=self.f.connect
        with closing(self.connect()) as db,db:
            desktop_alert.configure(db,True,self.now-timedelta(days=1))

    def add(self,stamp):
        return self.f.write("INSERT INTO entries(kind,content,due) VALUES('task','synthetic-clock',?)",(stamp,))

    def test_absolute_due_not_lexical(self):
        past=self.add('2026-12-26T09:00:00+08:00')
        future=self.add('2026-12-26T00:05:00-08:00')
        reminders.collect(self.connect,self.now)
        self.assertEqual(self.f.query('SELECT entry_id FROM reminder_inbox'),[(past,)])
        self.assertTrue(desktop_alert.claim(self.connect,self.now))
        self.assertEqual(self.f.query('SELECT entry FROM desktop_sent'),[(past,)])
        self.assertFalse(desktop_alert.claim(self.connect,self.now))

    def test_already_collected_future_not_claimed(self):
        past=self.add('2026-12-26T09:00:00+08:00')
        future=self.add('2026-12-26T00:05:00-08:00')
        self.f.write('INSERT INTO reminder_inbox(entry_id,due) SELECT id,due FROM entries')
        self.assertEqual([r['id'] for r in reminders.pending(self.connect,self.now)],[past])
        self.assertTrue(desktop_alert.claim(self.connect,self.now))
        self.assertEqual(self.f.query('SELECT entry FROM desktop_sent'),[(past,)])

    def test_worker_crossed_quiet_boundary(self):
        evening=self.now.replace(hour=21,minute=59,second=59)
        self.add(evening.astimezone(life.UTC).isoformat())
        reminders.collect(self.connect,evening)
        late=evening+timedelta(seconds=1)
        receipts=desktop_alert.claim_receipts(self.connect,evening)
        self.assertEqual(len(receipts),1)
        with patch('desktop_alert.datetime') as clock,patch('desktop_alert.subprocess.run') as pop:
            clock.now.return_value=late
            self.assertTrue(desktop_alert._busy.acquire(False))
            desktop_alert.banner(self.connect,receipts)
            pop.assert_not_called()

        self.assertEqual(self.f.query('SELECT * FROM desktop_sent'),[])
        morning=(evening+timedelta(days=1)).replace(hour=7,minute=0,second=0)
        self.assertTrue(desktop_alert.claim(self.connect,morning))
        self.assertFalse(desktop_alert.claim(self.connect,morning))

    def test_script_defers_only_explicit_quiet_exit(self):
        self.add(self.now.astimezone(life.UTC).isoformat())
        reminders.collect(self.connect,self.now)
        for code in (75,1):
            receipts=desktop_alert.claim_receipts(self.connect,self.now)
            self.assertEqual(len(receipts),1)
            with patch('desktop_alert.datetime') as clock,patch('desktop_alert.subprocess.run') as pop:
                clock.now.return_value=self.now
                pop.return_value=subprocess.CompletedProcess(args=[],returncode=code)
                self.assertTrue(desktop_alert._busy.acquire(False))
                desktop_alert.banner(self.connect,receipts)
                pop.assert_called_once()
            expected=0 if code==75 else 1
            self.assertEqual(len(self.f.query('SELECT * FROM desktop_sent')),expected)
        self.assertFalse(desktop_alert.claim(self.connect,self.now))

    def test_pending_absolute_order(self):
        a=self.add('2026-12-26T08:57:00+08:00')
        b=self.add('2026-12-26T00:59:00+00:00')
        reminders.collect(self.connect,self.now)
        self.assertEqual([r['id'] for r in reminders.pending(self.connect,self.now)],[a,b])
