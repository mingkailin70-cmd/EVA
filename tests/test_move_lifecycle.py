from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sqlite3

import goals_local
import life
import reminders
import weekly_review


class MoveLifecycle(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"synthetic.sqlite3"
        self.now=datetime(2026,12,26,8,tzinfo=life.BJ)
        with closing(self.connect()) as db,db:
            db.execute("""CREATE TABLE entries(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,
                content TEXT NOT NULL,due TEXT,done INTEGER NOT NULL DEFAULT 0,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,review_at TEXT)""")
            life.initialize(db);reminders.initialize(db);goals_local.initialize(db);weekly_review.initialize(db)
            db.executemany("INSERT INTO memory_access VALUES(?)",[("a",),("b",)])
        with weekly_review._lock:weekly_review._pending.clear()

    def connect(self):
        db=sqlite3.connect(self.path)
        db.row_factory=sqlite3.Row
        return db

    def write(self,sql,params=()):
        with closing(self.connect()) as db,db:return db.execute(sql,params).lastrowid

    def query(self,sql):
        with closing(self.connect()) as db:return [tuple(r) for r in db.execute(sql)]

    def goal(self,gid,*specs):
        self.write("INSERT INTO goals(id,title,total) VALUES(?,?,?)",(gid,f"synthetic-goal-{gid}",len(specs)))
        ids=[]
        for spec in specs:
            due,done=spec if isinstance(spec,tuple) else (spec,0)
            i=self.write("INSERT INTO entries(kind,content,due,done) VALUES('task',?,?,?)",
                         (f"synthetic-step-{gid}",due.isoformat() if due else None,done))
            self.write("INSERT INTO goal_steps VALUES(?,?)",(gid,i));ids.append(i)
        return ids

    def busy(self,minutes):
        return self.write("INSERT INTO entries(kind,content,due) VALUES('task','synthetic-other',?)",((self.now+timedelta(minutes=minutes)).isoformat(),))

    def snapshot(self):
        return self.query("SELECT * FROM entries ORDER BY id")

    def request(self,action,session="a",**args):
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            return weekly_review.change(db,dict(action=action,session=session,**args),self.now)

    def review(self,gid,session="a"):
        return self.request("review_move",session,id=gid)

    def confirm(self,t,session="a"):
        return self.request("confirm_move",session,token=t)

    def cancel(self,t,session="a"):
        return self.request("cancel_move",session,token=t)

    def fixture(self):
        due=self.now+timedelta(minutes=1)
        ids=self.goal(1,due)
        self.busy(1)
        return ids[0]

    def test_original_starts_between_preview_and_confirm(self):
        eid=self.fixture()
        v=self.review(1);self.assertEqual([i["id"]for i in v["items"]],[eid])
        before=self.snapshot()
        self.now+=timedelta(minutes=2)
        self.assertGreater(datetime.fromisoformat(v["items"][0]["due"]),self.now)
        with self.assertRaisesRegex(ValueError,"原步骤可能已开始"):self.confirm(v["token"])
        self.assertEqual(self.snapshot(),before)
        with self.assertRaises(ValueError):self.confirm(v["token"])
        self.assertIsNone(self.review(1)["token"])

    def test_exact_start_is_already_too_late(self):
        self.fixture();v=self.review(1)
        before=self.snapshot();self.now+=timedelta(minutes=1)
        with self.assertRaisesRegex(ValueError,"原步骤可能已开始"):self.confirm(v["token"])
        self.assertEqual(self.snapshot(),before)

    def test_before_original_start_and_future_target_is_allowed(self):
        eid=self.fixture();v=self.review(1)
        self.now+=timedelta(seconds=30)
        self.assertTrue(self.confirm(v["token"])["ok"])
        self.assertEqual(self.query(f"SELECT due,done FROM entries WHERE id={eid}"),[(v["items"][0]["due"],0)])
        with self.assertRaises(ValueError):self.confirm(v["token"])

    def test_whole_multi_move_is_prechecked_before_writing(self):
        ids=self.goal(1,self.now-timedelta(hours=3),self.now+timedelta(minutes=1))
        self.busy(1)
        v=self.review(1);self.assertEqual({i['id']for i in v['items']},set(ids));before=self.snapshot()
        self.now+=timedelta(minutes=2)
        # Inspect inside the transaction before rollback to prove no earlier UPDATE occurred.
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            n=db.total_changes
            with self.assertRaisesRegex(ValueError,"原步骤可能已开始"):
                weekly_review.change(db,dict(action="confirm_move",session="a",token=v["token"]),self.now)
            self.assertEqual(db.total_changes,n)
            db.rollback()
        self.assertEqual(self.snapshot(),before)

    def test_new_empty_preview_revokes_same_owner_old_ticket(self):
        self.fixture();self.goal(2,self.now+timedelta(hours=4))
        old=self.review(1);self.assertIsNone(self.review(2)["token"])
        before=self.snapshot()
        with self.assertRaises(ValueError):self.confirm(old["token"])
        self.assertEqual(self.snapshot(),before)

    def test_failed_fresh_preview_revokes_old_ticket(self):
        self.fixture();old=self.review(1)
        with self.assertRaises(ValueError):self.review(999)
        with self.assertRaises(ValueError):self.confirm(old['token'])

    def test_cancel_idempotent_owner_bound(self):
        self.fixture();v=self.review(1);before=self.snapshot()
        self.assertEqual(self.cancel(v["token"],"b"),{"ok":True,"cancelled":False})
        self.assertEqual(self.cancel(v["token"]),{"ok":True,"cancelled":True})
        self.assertEqual(self.cancel(v["token"]),{"ok":True,"cancelled":False})
        with self.assertRaises(ValueError):self.confirm(v["token"])
        self.assertEqual(self.snapshot(),before)

    def test_other_owner_new_preview_does_not_revoke(self):
        self.fixture();self.goal(2,self.now+timedelta(hours=4))
        t=self.review(1,"a")["token"]
        self.assertIsNone(self.review(2,"b")["token"])
        self.assertTrue(self.confirm(t,"a")["ok"])

    def test_cancel_move_does_not_cancel_other_action(self):
        self.write("INSERT INTO entries(kind,content) VALUES('memory','我的学习目标是英语')")
        t=self.request("review_week",slots=["0 19:00","2 19:00","4 19:00"])["token"]
        self.assertEqual(self.cancel(t),{"ok":True,"cancelled":False})
        self.assertTrue(self.request("confirm_week",token=t)["ok"])

    def test_done_step_preserved_and_stale_after_progress(self):
        done,eid=self.goal(1,(self.now-timedelta(days=2),1),self.now-timedelta(hours=5))
        v=self.review(1);self.assertEqual(v["completed_preserved"],[str(done)])
        self.assertEqual([i["id"]for i in v["items"]],[eid])
        self.write("UPDATE entries SET done=1 WHERE id=?",(eid,))
        before=self.snapshot()
        with self.assertRaises(ValueError):self.confirm(v["token"])
        self.assertEqual(self.snapshot(),before)
        self.assertIsNone(self.review(1)["token"])

    def test_revoke_regrant_and_new_source_reject_old(self):
        self.fixture();v=self.review(1)
        self.write("DELETE FROM memory_access WHERE session='a'")
        self.write("INSERT INTO memory_access VALUES('a')")
        before=self.snapshot()
        with self.assertRaises(ValueError):self.confirm(v["token"])
        self.assertEqual(self.snapshot(),before)
        v=self.review(1)
        self.write("UPDATE entries SET content='new synthetic text' WHERE kind='task' AND id=1")
        before=self.snapshot()
        with self.assertRaises(ValueError):self.confirm(v["token"])
        self.assertEqual(self.snapshot(),before)

    def test_cancel_and_confirm_serialize_once(self):
        self.fixture();v=self.review(1);before=self.snapshot()
        def act(mode):
            if mode=="cancel":return self.cancel(v["token"])["cancelled"]
            try:return self.confirm(v["token"])["ok"]
            except ValueError:return False
        with ThreadPoolExecutor(2) as pool:
            cancelled,confirmed=pool.map(act,("cancel","confirm"))
        self.assertEqual(int(cancelled)+int(confirmed),1)
        self.assertEqual(self.snapshot()==before,cancelled)

    def test_no_actual_reminder_collection_on_preview_or_cancel(self):
        self.fixture();v=self.review(1);self.cancel(v["token"]);self.review(1)
        for t in ("reminder_inbox","life_inbox","desktop_sent"):
            self.assertEqual(self.query(f"SELECT count(*) FROM {t}"),[(0,)])
