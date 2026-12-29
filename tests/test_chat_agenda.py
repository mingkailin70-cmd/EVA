from datetime import datetime, timezone
import sqlite3
import unittest
from task_loop import agenda_preview
from chat_capabilities import PendingDrafts, reference_day, date_label


class Agenda(unittest.TestCase):
    def test_approval_across_midnight(self):
        before=datetime(2026,12,31,15,59,59,tzinfo=timezone.utc)
        after=datetime(2026,12,31,16,0,tzinfo=timezone.utc)
        day=reference_day(before)
        self.assertEqual(date_label(day,"明天"),"2027-01-01")
        self.assertEqual(date_label(day,"未来7天"),"2026-12-31 至 2027-01-06")
        drafts=PendingDrafts()
        for tool in ("tasks.list","tasks.conflicts","plan.review"):
            proposal=dict(tool=tool,query="明天")
            key=drafts.issue("one",proposal,(),day=day)
            self.assertIsNone(drafts.consume("other",key,(),at=before))
            self.assertIsNone(drafts.consume("one",key,(),at=after))
            self.assertIsNone(drafts.consume("one",key,(),at=before))
            key=drafts.issue("one",proposal,(),day=day)
            self.assertEqual(drafts.consume("one",key,(),at=before),proposal)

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

    def test_draft_expiry_while_queued_and_local_turn(self):
        now = [0]
        drafts = PendingDrafts(clock=lambda:now[0])
        proposal = dict(tool="tasks.suggest_move",query="明天")
        token = drafts.issue("owner",proposal,(),lifetime=10)
        entry = drafts.take_turn("owner",token)
        self.assertIsNone(drafts.consume("owner",token,()))
        self.assertIsNone(drafts.validate(entry,("changed",)))
        now[0] = 11
        self.assertIsNone(drafts.validate(entry,()))
        token = drafts.issue("owner",proposal,())
        self.assertIsNone(drafts.take_turn("owner",None))
        self.assertIsNone(drafts.consume("owner",token,()))

    def test_week_spans_new_year(self):
        self.assertEqual(date_label(datetime(2026,12,27).date(),"下周"),
                         "2026-12-28 至 2027-01-03")
