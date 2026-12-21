from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import server, weekly_review as weekly

class Weekly(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(server,'DB',Path(temp.name)/'db'))
        server.initialize()
        self.now=datetime(2026,12,21,4,tzinfo=timezone.utc)
        with closing(server.connect()) as db,db:
            db.execute("INSERT INTO memory_access VALUES('a')")
            db.execute("INSERT INTO entries(kind,content) VALUES('memory','我的学习目标是英语')")
            db.execute("INSERT INTO entries(kind,content,due) VALUES('task','occupied','2026-12-28T11:00:00+00:00')")

    def action(self,token=None,session='a'):
        p=dict(action='review_week',slots=['0 19:00','2 19:00','4 19:00'],session=session)
        if token:p=dict(action='confirm_week',token=token,session=session)
        with closing(server.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            return weekly.change(db,p,self.now)

    def count(self):
        with closing(server.connect()) as db:
            return db.execute("SELECT count(*) FROM goal_steps").fetchone()[0]

    def test_concurrent(self):
        view=self.action()
        self.assertTrue(view['items'][0]['shifted'])
        self.assertEqual(self.count(),0)
        self.assertRaises(ValueError,self.action,view['token'],'b')
        def apply(_):
            try:return self.action(view['token'])['ok']
            except ValueError:return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(apply,range(2))),1)
        self.assertEqual(self.count(),3)
        self.assertRaises(ValueError,self.action)

    def test_expired(self):
        t=self.action()['token']
        self.now+=timedelta(minutes=5)
        self.assertRaises(ValueError,self.action,t)
        self.assertEqual(self.count(),0)

    def test_stale(self):
        t=self.action()['token']
        with closing(server.connect()) as db,db:
            db.execute("UPDATE entries SET done=1 WHERE kind='task'")
        self.assertRaises(ValueError,self.action,t)
        self.assertEqual(self.count(),0)

    def test_revoke_then_regrant(self):
        t=self.action()['token']
        with closing(server.connect()) as db,db:
            db.execute("DELETE FROM memory_access")
            db.execute("INSERT INTO memory_access VALUES('a')")
        self.assertRaises(ValueError,self.action,t)
        self.assertEqual(self.count(),0)

    def test_restart(self):
        t=self.action()['token']
        import sys, subprocess, os
        script = """
import sys, server, weekly_review
from datetime import datetime
server.initialize()
with server.connect() as db:
    db.execute('BEGIN IMMEDIATE')
    try:
        weekly_review.change(db,dict(action='confirm_week',session='a',token=sys.argv[1]),datetime.fromisoformat(sys.argv[2]))
    except ValueError as exc:
        assert '已提交' in str(exc)
    else:
        raise AssertionError('old ticket accepted')
"""
        subprocess.run([sys.executable,'-B','-c',script,t,self.now.isoformat()],
                       env={**os.environ,'EVA_DB':str(server.DB),'EVA_NO_MODEL':'1'},check=True)
        self.assertEqual(self.count(),0)

    def test_atomic_rollback(self):
        import sqlite3
        t=self.action()['token']
        with closing(server.connect()) as db,db:
            db.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON goal_steps
                WHEN (SELECT count(*) FROM goal_steps)=1 BEGIN SELECT RAISE(ABORT,'simulated'); END""")
        self.assertRaises(sqlite3.IntegrityError,self.action,t)
        self.assertEqual(self.count(),0)
        with closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0],2)

    def test_move(self):
        with closing(server.connect()) as db,db:
            db.execute("INSERT INTO goals(id,title,total) VALUES(12,'英语',1)")
            db.execute("INSERT INTO entries(id,kind,content,due) VALUES(98,'task','复习','2026-12-18T10:00:00+00:00')")
            db.execute("INSERT INTO goal_steps VALUES(12,98)")
        def move(token=None, action="confirm_move"):
            p = dict(action=action, token=token) if token else dict(action="review_move",id=12)
            with closing(server.connect()) as db,db:
                db.execute("BEGIN IMMEDIATE")
                return weekly.change(db,dict(session="a",**p),self.now)
        ticket = move()["token"]
        with closing(server.connect()) as db,db:
            db.execute("UPDATE entries SET content='英语复习' WHERE id=98")
        self.assertRaises(ValueError,move,ticket)
        result = move()
        ticket = result["token"]
        self.assertRaises(ValueError,move,ticket,"confirm_week")
        self.assertTrue(move(ticket)["ok"])
        self.assertRaises(ValueError,move,ticket)
        with closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT due FROM entries WHERE id=98").fetchone()[0],result["items"][0]["due"])
