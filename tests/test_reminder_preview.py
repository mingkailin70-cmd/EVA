from datetime import datetime,timezone
import sqlite3
import unittest
from reminder_preview import fields,save,TOOL
from chat_capabilities import checked_proposal


class Reminders(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("create table entries(id integer primary key,kind,content,due,done default 0)")
        self.now=datetime(2026,12,31,15,59,tzinfo=timezone.utc)

    def test_readback_and_equivalent_time(self):
        db=self.db
        with db:
            db.execute("begin immediate")
            r=save(db,"2027-01-01 00:30 看日出",self.now)
            self.assertEqual(r["writes"],1)
            self.assertEqual(db.execute("select due from entries").fetchone()[0],"2026-12-31T16:30:00+00:00")
            self.assertEqual(save(db,"2027-01-01 00:30:45 看日出",self.now)["writes"],0)
            self.assertEqual(save(db,"2027-01-01 00:30 集合",self.now)["writes"],1)

    def test_expired_and_malformed(self):
        with self.db:
            self.db.execute("begin immediate")
            with self.assertRaises(ValueError):
                save(self.db,"2026-12-31 23:59 过期",self.now)
        for query in ("2027-02-30 12:00 测试","明天","2027-01-01 00:01 ","2027-01-01 00:01 a\nb"):
            with self.assertRaises(ValueError):
                checked_proposal({"tool":TOOL,"query":query})
        self.assertEqual(self.db.execute("select count(*) from entries").fetchone()[0],0)

    def test_bad_readback_rolls_back(self):
        self.db.execute("create trigger change after insert on entries begin update entries set done=1; end")
        with self.assertRaises(RuntimeError),self.db:
            self.db.execute("begin immediate")
            save(self.db,"2027-01-01 09:00 合成",self.now)
        self.assertEqual(self.db.execute("select count(*) from entries").fetchone()[0],0)

    def test_duplicate_returns_actual_time_and_skips_elapsed(self):
        with self.db:
            self.db.execute("begin immediate")
            first=save(self.db,"2027-01-01 00:00:15 测量",self.now)
            query="2027-01-01 00:00:55 测量"
            duplicate=save(self.db,query,self.now)
            self.assertEqual(duplicate["id"],first["id"])
            self.assertEqual(duplicate["when"],"2027-01-01 00:00:15")
            now=datetime(2026,12,31,16,0,20,tzinfo=timezone.utc)
            new=save(self.db,query,now)
            self.assertEqual(new["writes"],1)
            self.assertEqual(new["when"],"2027-01-01 00:00:55")
            self.assertEqual(save(self.db,query,now)["id"],new["id"])

    def test_receipt_rechecks_live_row(self):
        from reminder_preview import receipt_key, receipt_answer, TIME_QUERY
        self.assertFalse(TIME_QUERY.fullmatch("几点？"))
        self.assertFalse(TIME_QUERY.fullmatch("把提醒改到几点合适？"))
        with self.db:
            self.db.execute("begin immediate")
            r=save(self.db,"2027-01-01 00:16 记录",self.now)
            key=receipt_key(self.db,r["id"])
            self.assertIn(r["when"],receipt_answer(self.db,key,self.now))
            self.db.execute("UPDATE entries SET content='其他'")
            self.assertNotIn(r["when"],receipt_answer(self.db,key,self.now))
            self.db.execute("DELETE FROM entries")
            self.assertIn("失效",receipt_answer(self.db,key,self.now))

    def test_duplicate_with_submillisecond_future_entry(self):
        from datetime import timedelta
        query="2027-01-01 00:30:45 合成"
        now=fields(query)[0]-timedelta(seconds=30)
        with self.db:
            self.db.execute("begin immediate")
            stamp=(now+timedelta(microseconds=1)).isoformat()
            first=self.db.execute("insert into entries(kind,content,due) values('task','合成',?)",(stamp,))
            retry=save(self.db,query,now)
            self.assertEqual(retry["state"],"already_exists")
            self.assertEqual(retry["id"],first.lastrowid)
            self.assertEqual(self.db.execute("select count(*) from entries").fetchone()[0],1)
