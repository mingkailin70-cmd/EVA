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
