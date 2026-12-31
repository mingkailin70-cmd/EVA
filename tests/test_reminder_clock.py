from contextlib import closing
from datetime import timedelta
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
        self.add('2026-12-26T00:05:00-08:00')
        reminders.collect(self.connect,self.now)
        self.assertEqual(self.f.query('SELECT entry_id FROM reminder_inbox'),[(past,)])
        self.assertTrue(desktop_alert.claim(self.connect,self.now))
        self.assertEqual(self.f.query('SELECT entry FROM desktop_sent'),[(past,)])
        self.assertFalse(desktop_alert.claim(self.connect,self.now))

    def test_already_collected_future_not_claimed(self):
        past=self.add('2026-12-26T09:00:00+08:00')
        self.add('2026-12-26T00:05:00-08:00')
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

    def test_equivalent_due_preserves_ack_and_desktop_receipt(self):
        old='2026-12-26T09:00:00+08:00'
        equivalent='2026-12-26T01:00:00Z'
        eid=self.add(old)
        reminders.collect(self.connect,self.now)
        self.assertEqual(desktop_alert.claim_receipts(self.connect,self.now),[(eid,old)])
        self.assertTrue(reminders.acknowledge(self.connect,eid,old))
        self.f.write("UPDATE entries SET due=? WHERE id=?",(equivalent,eid))
        reminders.collect(self.connect,self.now)
        self.assertEqual(self.f.query("SELECT entry_id,due,acknowledged FROM reminder_inbox"),[(eid,old,1)])
        self.assertEqual(reminders.pending(self.connect,self.now),[])
        self.assertEqual(desktop_alert.claim_receipts(self.connect,self.now),[])
        self.assertEqual(self.f.query("SELECT * FROM desktop_sent"),[(eid,old)])

    def test_equivalent_unread_pending_and_desktop_claim_once(self):
        old='2026-12-26T09:00:00+08:00'
        equivalent='2026-12-26T01:00:00Z'
        eid=self.add(old)
        reminders.collect(self.connect,self.now)
        receipt=desktop_alert.claim_receipts(self.connect,self.now)
        self.f.write("UPDATE entries SET due=? WHERE id=?",(equivalent,eid))
        reminders.collect(self.connect,self.now)
        self.assertEqual(self.f.query("SELECT entry_id,due FROM reminder_inbox"),[(eid,old)])
        self.assertEqual([x['id'] for x in reminders.pending(self.connect,self.now)],[eid])
        self.assertFalse(desktop_alert.claim(self.connect,self.now))
        desktop_alert.defer(self.connect,receipt)
        self.assertTrue(desktop_alert.claim(self.connect,self.now))
        self.assertFalse(desktop_alert.claim(self.connect,self.now))
        self.assertTrue(reminders.acknowledge(self.connect,eid,equivalent))
        self.assertEqual(reminders.pending(self.connect,self.now),[])

    def test_distinct_tasks_and_microsecond_remain_distinct(self):
        old='2026-12-26T09:00:00+08:00'
        later='2026-12-26T01:00:00.000001Z'
        eid=self.add(old)
        reminders.collect(self.connect,self.now)
        self.assertTrue(desktop_alert.claim(self.connect,self.now))
        self.assertTrue(reminders.acknowledge(self.connect,eid,old))
        self.f.write("UPDATE entries SET due=? WHERE id=?",(later,eid))
        other=self.add(old)
        reminders.collect(self.connect,self.now)
        self.assertEqual({r[0] for r in desktop_alert.claim_receipts(self.connect,self.now)},{eid,other})
        self.assertEqual({r['id'] for r in reminders.pending(self.connect,self.now)},{eid,other})

    def test_historical_aliases_read_once_ack_once_without_rewrite(self):
        old='2026-12-26T09:00:00+08:00'
        equivalent='2026-12-26T01:00:00Z'
        eid=self.add(equivalent)
        self.f.write("INSERT INTO reminder_inbox(entry_id,due) VALUES(?,?)",(eid,old))
        reminders.collect(self.connect,self.now)
        # Simulate duplicate receipts left by older code.
        self.f.write("INSERT OR IGNORE INTO reminder_inbox(entry_id,due) VALUES(?,?)",(eid,equivalent))
        self.f.write("INSERT INTO desktop_sent VALUES(?,?)",(eid,old))
        self.assertEqual([r['id'] for r in reminders.pending(self.connect,self.now)],[eid])
        self.assertFalse(desktop_alert.claim(self.connect,self.now))
        self.assertTrue(reminders.acknowledge(self.connect,eid,old))
        self.assertEqual(reminders.pending(self.connect,self.now),[])
        self.assertEqual(len(self.f.query("SELECT due FROM reminder_inbox")),2)
        self.assertFalse(reminders.acknowledge(self.connect,eid,equivalent))

    def test_acknowledged_historical_alias_and_concurrent_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        old='2026-12-26T09:00:00+08:00'
        equivalent='2026-12-26T01:00:00Z'
        stale=self.add(equivalent)
        self.f.write("INSERT INTO reminder_inbox VALUES(?,?,1)",(stale,old))
        self.f.write("INSERT INTO reminder_inbox VALUES(?,?,0)",(stale,equivalent))
        active=self.add(old)
        reminders.collect(self.connect,self.now)
        self.f.write("UPDATE entries SET due=? WHERE id=?",(equivalent,active))
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: reminders.collect(self.connect,self.now),range(2)))
            claims=list(pool.map(lambda _: desktop_alert.claim_receipts(self.connect,self.now),range(2)))
        self.assertEqual(sum(map(len,claims)),1)
        self.assertEqual(self.f.query("SELECT entry FROM desktop_sent"),[(active,)])
        self.assertEqual([r['id'] for r in reminders.pending(self.connect,self.now)],[active])
        self.assertEqual(len(self.f.query("SELECT entry_id FROM reminder_inbox")),3)
        self.assertEqual(self.f.query("SELECT acknowledged FROM reminder_inbox WHERE entry_id=1 ORDER BY acknowledged"),[(0,),(1,)])


    def recurring(self):
        with closing(self.connect()) as db,db:
            return life.change(db,dict(kind='reminder',label='synthetic failure',clock='08:00',
                cadence='daily',quiet=True),self.now-timedelta(days=1))['id']

    def exercise_banner(self,receipts,code=0):
        with patch('desktop_alert.datetime') as clock,patch('desktop_alert.subprocess.run') as pop:
            clock.now.return_value=self.now
            pop.return_value=subprocess.CompletedProcess(args=[],returncode=code)
            self.assertTrue(desktop_alert._busy.acquire(False))
            desktop_alert.banner(self.connect,receipts)
            return pop.call_count

    def test_claimed_but_acknowledged_or_cancelled_does_not_show_banner(self):
        task=self.add(self.now.astimezone(life.UTC).isoformat())
        rid=self.recurring()
        reminders.collect(self.connect,self.now)
        life.collect(self.connect,self.now)
        receipts=desktop_alert.claim_receipts(self.connect,self.now)
        self.assertEqual(len(receipts),2)
        due=next(d for e,d in receipts if e==task)
        self.assertTrue(reminders.acknowledge(self.connect,task,due))
        with closing(self.connect()) as db,db:
            self.assertTrue(life.change(db,dict(action='remove',id=rid),self.now)['ok'])
        self.assertEqual(reminders.pending(self.connect,self.now),[])
        self.assertEqual(self.exercise_banner(receipts),0)
        self.assertEqual(desktop_alert.claim_receipts(self.connect,self.now),[])

    def test_mixed_receipt_failure_keeps_inbox_and_no_retry(self):
        self.add(self.now.astimezone(life.UTC).isoformat())
        self.recurring()
        reminders.collect(self.connect,self.now)
        life.collect(self.connect,self.now)
        receipts=desktop_alert.claim_receipts(self.connect,self.now)
        self.assertEqual(len(receipts),2)
        with self.assertLogs(level='WARNING') as logs:
            self.assertEqual(self.exercise_banner(receipts,1),1)
        self.assertIn('Check EVA inbox',logs.output[0])
        self.assertEqual(set(r['id'] for r in reminders.pending(self.connect,self.now)),set(e for e,d in receipts))
        self.assertEqual(desktop_alert.claim_receipts(self.connect,self.now),[])
        for e,d in receipts:self.assertTrue(reminders.acknowledge(self.connect,e,d))
        self.assertEqual(reminders.pending(self.connect,self.now),[])

    def test_claimed_rescheduled_task_does_not_hide_remaining_recurring(self):
        task=self.add(self.now.astimezone(life.UTC).isoformat())
        self.recurring()
        reminders.collect(self.connect,self.now)
        life.collect(self.connect,self.now)
        receipts=desktop_alert.claim_receipts(self.connect,self.now)
        self.f.write('UPDATE entries SET due=? WHERE id=?',
            ((self.now+timedelta(hours=1)).isoformat(),task))
        self.assertEqual(len(receipts),2)
        self.assertEqual(self.exercise_banner(receipts),1)
        self.assertEqual([r['id'] for r in reminders.pending(self.connect,self.now)],
            [e for e,d in receipts if e<0])

    def test_ack_rechecks_live_task_before_consuming_receipt(self):
        stamp = self.now.isoformat()
        for change in ("UPDATE entries SET done=1", "UPDATE entries SET due=NULL",
                       "UPDATE entries SET due='2026-12-27T01:00:00Z'", "DELETE FROM entries"):
            with self.subTest(change=change):
                eid = self.add(stamp)
                reminders.collect(self.connect, self.now)
                self.f.write(change + " WHERE id=?", (eid,))
                self.assertFalse(reminders.acknowledge(self.connect, eid, stamp))
                self.assertEqual(self.f.query("SELECT DISTINCT acknowledged FROM reminder_inbox"), [(0,)])

    def test_ack_replay_cannot_claim_unread_alias_after_equivalent_read(self):
        old = self.now.isoformat()
        equivalent = self.now.astimezone(life.UTC).isoformat()
        eid = self.add(old)
        self.f.write("INSERT INTO reminder_inbox VALUES(?,?,1)", (eid, old))
        self.f.write("INSERT INTO reminder_inbox VALUES(?,?,0)", (eid, equivalent))
        self.assertFalse(reminders.acknowledge(self.connect, eid, equivalent))
        self.assertEqual(self.f.query("SELECT acknowledged FROM reminder_inbox ORDER BY acknowledged"), [(0,), (1,)])

    def test_ack_rolls_back_if_task_changed_during_write(self):
        due = self.now.isoformat()
        eid = self.add(due)
        reminders.collect(self.connect, self.now)
        self.f.write("CREATE TRIGGER conflict AFTER UPDATE ON reminder_inbox BEGIN UPDATE entries SET done=1; END")
        self.assertFalse(reminders.acknowledge(self.connect, eid, due))
        self.assertEqual(self.f.query("SELECT done FROM entries"), [(0,)])
        self.assertEqual(self.f.query("SELECT acknowledged FROM reminder_inbox"), [(0,)])
