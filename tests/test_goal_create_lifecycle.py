"""Goal creation preview authorization: isolated SQLite, no model or notices."""
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import goals_local
import life

class GoalCreation(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""CREATE TABLE entries(
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, content TEXT NOT NULL,
            due TEXT, done INTEGER NOT NULL DEFAULT 0);""")
        life.initialize(self.db)
        goals_local.initialize(self.db)
        self.now=datetime(2030,1,1,0,0,tzinfo=timezone.utc)
        self.db.commit()
        with goals_local._lock:goals_local._pending.clear()
    def tearDown(self):
        with goals_local._lock:goals_local._pending.clear()
        self.db.close()
    def call(self,p):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return goals_local.change(self.db,p,self.now)
    def preview(self,title='goal',owner='a',**kwargs):
        data=dict(action='preview',session=owner,title=title,start='2030-01-02',clock='12:00',interval=1,count=2)
        data.update(kwargs)
        return self.call(data)['token']
    def finish(self,token,owner='a',action='confirm'):
        return self.call(dict(action=action,session=owner,token=token))
    def count(self):
        return tuple(self.db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('goals','goal_steps','entries'))
    def test_owner_and_cancel(self):
        token=self.preview()
        self.assertFalse(self.finish(token,'b','cancel_goal')['cancelled'])
        with self.assertRaises(ValueError):self.finish(token,'b')
        self.assertTrue(self.finish(token,'a','cancel_goal')['cancelled'])
        self.assertFalse(self.finish(token,'a','cancel_goal')['cancelled'])
        with self.assertRaises(ValueError):self.finish(token)
        self.assertEqual(self.count(),(0,0,0))
    def test_replacement_and_invalid_new(self):
        token=self.preview()
        newer=self.preview('new')
        with self.assertRaises(ValueError):self.finish(token)
        with self.assertRaises(ValueError):self.preview('')
        with self.assertRaises(ValueError):self.finish(newer)
        self.assertEqual(self.count(),(0,0,0))
    def test_old_cancel_does_not_revoke_new_or_other_session(self):
        old=self.preview()
        other=self.preview('other','b',clock='14:00')
        new=self.preview('new')
        self.assertFalse(self.finish(old,'a','cancel_goal')['cancelled'])
        self.assertTrue(self.finish(new)['ok'])
        self.assertTrue(self.finish(other,'b')['ok'])
        with self.assertRaises(ValueError):self.finish(new)
        self.assertEqual(self.count(),(2,4,4))
    def test_no_legacy_or_malformed_owner(self):
        for owner in (None,'','invalid space',123):
            with self.assertRaises(ValueError):self.preview(owner=owner)
        token=self.preview()
        with self.assertRaises(ValueError):self.call(dict(action='confirm',token=token))
        self.assertEqual(self.count(),(0,0,0))
        self.assertTrue(self.finish(token)['ok'])
    def test_expiry_and_changed_schedule(self):
        with patch.object(goals_local.time,'monotonic',return_value=1000):
            token=self.preview()
        with patch.object(goals_local.time,'monotonic',return_value=1300):
            with self.assertRaises(ValueError):self.finish(token)
        token=self.preview()
        with self.db:self.db.execute("INSERT INTO entries(kind,content,due) VALUES('task','other','2030-01-02T04:00:00+00:00')")
        with self.assertRaises(ValueError):self.finish(token)
        self.assertEqual(self.count(),(0,0,1))

if __name__=='__main__':unittest.main()
