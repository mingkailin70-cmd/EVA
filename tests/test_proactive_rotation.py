from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
import tempfile
import unittest
from pathlib import Path

import life
import proactive
import reminders


class ConflictRotation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'synthetic.sqlite3'
        self.now = datetime(2026,12,26,8,tzinfo=life.BJ)
        with closing(self.connect()) as db,db:
            db.execute("""CREATE TABLE entries(id INTEGER PRIMARY KEY, kind TEXT NOT NULL,
              content TEXT NOT NULL, due TEXT, done INTEGER NOT NULL DEFAULT 0,
              created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            life.initialize(db)
            proactive.initialize(db)
            reminders.initialize(db)
            proactive.configure(db,True)

    def connect(self):
        db=sqlite3.connect(self.path)
        db.row_factory=sqlite3.Row
        return db

    def insert(self,*times):
        with closing(self.connect()) as db,db:
            return [db.execute("INSERT INTO entries(kind,content,due) VALUES('task',?,?)",
              (f'synthetic-{n}',self.at(s))).lastrowid for n,s in enumerate(times)]

    def at(self,clock):
        # synthetic absolute offsets are recognized as the same actual minute
        return f'2026-12-26T{clock}:00+08:00' if len(clock)==5 else clock

    def update(self,sql,params=()):
        with closing(self.connect()) as db,db:db.execute(sql,params)

    def get(self,sql):
        with closing(self.connect()) as db:return [tuple(r) for r in db.execute(sql)]

    def tick(self):
        proactive.collect(self.connect,self.now)
        return self.current()

    def current(self):
        with closing(self.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            return proactive.view(db,self.now)

    def conflict(self):
        return next((c for c in self.tick()['cards'] if c['kind']=='conflict'),None)

    def ack(self,card,kind='conflict'):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            return proactive.dismiss(db,kind,card['signature'],self.now)

    def test_two_groups_not_blocked_by_dismissal(self):
        ids=self.insert('09:00','09:00','10:30','10:30')
        a=self.conflict()
        self.assertEqual([r['id']for r in a['sources']],ids[:2])
        self.assertTrue(self.ack(a))
        b=self.conflict()
        self.assertEqual([r['id']for r in b['sources']],ids[2:])
        self.assertFalse(self.ack(a))
        self.assertTrue(self.ack(b))
        self.assertIsNone(self.conflict())
        self.assertEqual(len(self.get('SELECT * FROM proactive_conflict_seen')),2)

    def test_every_hidden_member_participates(self):
        ids=self.insert(*(['09:00']*4))
        first=self.conflict()
        self.assertEqual(first['count'],4)
        self.assertTrue(self.ack(first));self.assertIsNone(self.conflict())
        self.update('UPDATE entries SET done=1 WHERE id=?',(ids[3],))
        self.insert('09:00')
        nxt=self.conflict()
        self.assertEqual(nxt['count'],4)
        self.assertEqual(nxt['sources'],first['sources'])
        self.assertNotEqual(nxt['signature'],first['signature'])

    def test_edit_title_not_a_new_collision(self):
        ids=self.insert('09:00','09:00')
        a=self.conflict()
        self.update("UPDATE entries SET content='new synthetic label' WHERE id=?",(ids[0],))
        b=self.conflict()
        self.assertEqual(a['signature'],b['signature'])
        self.assertNotEqual(a['sources'],b['sources'])
        self.assertTrue(self.ack(b))
        self.update("UPDATE entries SET content='edited again' WHERE id=?",(ids[1],))
        self.assertIsNone(self.conflict())

    def test_same_minute_offset_and_seconds(self):
        ids=self.insert('09:00','2026-12-26T01:00:20+00:00')
        a=self.conflict();self.assertEqual(a['count'],2);self.assertTrue(self.ack(a))
        self.update("UPDATE entries SET due=? WHERE id=?",('2026-12-26T09:00:40+08:00',ids[0]))
        self.assertIsNone(self.conflict())

    def test_cancellation_resolution_no_stale_card(self):
        ids=self.insert('09:00','09:00','10:00','10:00')
        a=self.conflict()
        self.update("UPDATE entries SET kind='cancelled',due=NULL WHERE id=?",(ids[0],))
        self.assertFalse(self.ack(a))
        self.assertEqual([r['id']for r in self.conflict()['sources']],ids[2:])
        self.assertTrue(self.ack(self.conflict()))
        self.assertIsNone(self.conflict())

    def test_expiry_clears_receipt_and_new_due_not_suppressed(self):
        ids=self.insert('09:00','09:00')
        self.assertTrue(self.ack(self.conflict()))
        self.now=self.now.replace(hour=9,minute=1)
        self.assertIsNone(self.conflict());self.assertFalse(self.get('SELECT * FROM proactive_conflict_seen'))
        self.update("UPDATE entries SET due=? WHERE id IN (?,?)",(self.at('11:00'),*ids))
        self.assertIsNotNone(self.conflict())

    def test_quiet_hours_and_disable_defer_not_reissue(self):
        self.insert('09:00','09:00','10:00','10:00')
        self.assertTrue(self.ack(self.conflict()))
        self.now=self.now.replace(hour=6)
        self.assertTrue(self.tick()['quiet']);self.assertEqual(self.tick()['cards'],[])
        self.now=self.now.replace(hour=8)
        with closing(self.connect()) as db,db:proactive.configure(db,False)
        self.assertFalse(self.tick()['enabled'])
        self.assertEqual(self.tick()['cards'],[])
        with closing(self.connect()) as db,db:proactive.configure(db,True)
        self.assertEqual(self.conflict()['sources'][0]['due'],self.at('10:00'))

    def test_other_cards_unchanged_and_not_written_to_inbox(self):
        self.insert('07:00','09:00','09:00')
        with closing(self.connect()) as db,db:db.execute("INSERT INTO entries(kind,content) VALUES('task','synthetic-undated')")
        before=self.get('SELECT * FROM entries ORDER BY id')
        cards=self.tick()['cards']
        self.assertEqual([c['kind']for c in cards],['conflict','overdue','unscheduled'])
        overdue=cards[1];self.assertTrue(self.ack(overdue,'overdue'))
        self.assertEqual([c['kind']for c in self.tick()['cards']],['conflict','unscheduled'])
        self.assertEqual(self.get('SELECT * FROM entries ORDER BY id'),before)
        self.assertEqual(self.get('SELECT * FROM reminder_inbox'),[])
        self.assertEqual(self.get('SELECT * FROM life_inbox'),[])
        self.assertEqual(self.get('SELECT * FROM desktop_sent'),[])

    def old_receipt(self,slot):
        with closing(self.connect()) as db,db:
            rows=[dict(r)for r in db.execute("""SELECT id,content,due,created FROM entries
              WHERE strftime('%Y-%m-%d %H:%M',due)=? ORDER BY julianday(due),id LIMIT 3""",(slot,))]
            n=db.execute("SELECT count(*) FROM entries WHERE strftime('%Y-%m-%d %H:%M',due)=?",(slot,)).fetchone()[0]
            db.execute("INSERT INTO proactive_cards VALUES('conflict',?,?,1)",
                (proactive._digest(['conflict',n,rows]),self.now.isoformat()))

    def test_legacy_small_receipt_migration(self):
        ids=self.insert('09:00','09:00','10:00','10:00')
        self.old_receipt('2026-12-26 01:00')
        self.assertEqual([r['id']for r in self.conflict()['sources']],ids[2:])
        self.assertEqual(len(self.get('SELECT * FROM proactive_conflict_seen')),1)

    def test_legacy_later_receipt_survives_new_earlier_group(self):
        ids=self.insert('09:00','09:00','10:00','10:00')
        self.old_receipt('2026-12-26 02:00')
        a=self.conflict();self.assertEqual([r['id']for r in a['sources']],ids[:2])
        self.assertTrue(self.ack(a))
        self.assertIsNone(self.conflict())

    def test_legacy_large_group_is_not_falsely_marked_seen(self):
        self.insert(*(['09:00']*4))
        self.old_receipt('2026-12-26 01:00')
        new=self.conflict();self.assertEqual(new['count'],4)
        self.assertTrue(self.ack(new));self.assertIsNone(self.conflict())

    def test_horizon_and_completed_excluded(self):
        self.insert('09:00','2026-12-28T09:00:00+08:00','2026-12-28T09:00:00+08:00')
        with closing(self.connect()) as db,db:db.execute("INSERT INTO entries(kind,content,due,done) VALUES('task','completed',?,1)",(self.at('09:00'),))
        self.assertIsNone(self.conflict())

if __name__=='__main__':unittest.main()
