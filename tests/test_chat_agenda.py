from datetime import datetime, timezone
import sqlite3
import unittest
from task_loop import agenda_preview


class Agenda(unittest.TestCase):
    def test_local_midnight_and_same_minute(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute("create table entries(id integer primary key,kind text,content text,done int,due text)")
        db.executemany("insert into entries(kind,content,done,due) values('task',?,?,?)",[
            ("late",0,"2026-12-29T15:59:00+00:00"),
            ("abc",0,"2026-12-29T16:00:01+00:00"),
            ("xyz",0,"2026-12-29T16:00:50+00:00"),
            ("done",1,"2026-12-29T16:00:00+00:00"),
            ("next",0,"2026-12-30T16:00:00+00:00")])
        db.execute("pragma query_only=on")
        now=datetime(2026,12,29,12,tzinfo=timezone.utc)
        for conflicts in (True,False):
            result=agenda_preview(db,"明天",now,conflicts=conflicts)
            for key in ("abc","xyz","00:00"):
                self.assertIn(key,result)
            for key in ("next","late","done"):
                self.assertNotIn(key,result)
        with self.assertRaises(ValueError):
            agenda_preview(db,"unknown",now,conflicts=False)
