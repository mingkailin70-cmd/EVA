from datetime import datetime, timezone
import sqlite3
import unittest
from task_loop import agenda_preview
from chat_capabilities import PendingDrafts, reference_day, date_label


class Agenda(unittest.TestCase):
    def test_explicit_contrast_keeps_tool_and_replaces_date(self):
        from chat_capabilities import scope_edit, AGENDA, ScopeQuestion
        now = datetime(2028, 2, 28, 12, tzinfo=timezone.utc)
        day = reference_day(now)
        self.assertEqual(date_label(day, "明日"), "2028-02-29")
        with self.assertRaises(ValueError):
            date_label(day, "未知时段")
        cards = PendingDrafts()
        for tool in AGENDA:
            for text in ("不是今天，是明天。", "不对，别查今日，改查明日", "不看今天只看明天"):
                token = cards.issue("test", dict(tool=tool,query="今天"), (), day=day)
                revised = cards.revise_scope("test", token, (), scope_edit(text), at=now)
                self.assertEqual((revised["tool"],revised["query"],revised["dateLabel"]),
                                 (tool,"明天","2028-02-29"))
                self.assertIsNone(cards.consume("test",token,(),at=now))
        for text in ("不是今天，是今日", "不是今天，是明天上午", "不是今天，是明天吗？",
                     "翻译：不是今日，是明日", "别查今天，改查明天，再发给同事", "不是今天"):
            self.assertIsNone(scope_edit(text))
        key = cards.issue("test",dict(tool="plan.review",query="今天"),(),day=day)
        question = cards.revise_scope("test",key,(),scope_edit("不是今天，而是明天"),at=now)
        self.assertIsInstance(question, ScopeQuestion)

    def test_initial_model_scope_conflicts_require_clarification(self):
        from chat_capabilities import route_stream
        frame = '@EVA:{"tool":"tasks.list","query":"今天"}'
        for user in ("明天的待办有哪些？", "今天和明天的安排", "今天下午的待办", "下星期的待办", "未来168小时的任务"):
            proposal, diag, question = {}, {}, {}
            answer = "".join(route_stream([frame[:7],frame[7:]],proposal,diagnostics=diag,
                                          clarification=question,user_text=user))
            self.assertFalse(proposal)
            self.assertEqual(question, {"tool":"tasks.list"})
            self.assertEqual(diag["failure"], "scope_conflict")
            self.assertIn("尚未执行",answer)
        for user in ("今日还有什么安排", "查一下今天的待办"):
            proposal = {}
            list(route_stream([frame],proposal,user_text=user))
            self.assertEqual(proposal["query"], "今天")
        proposal = {}
        list(route_stream(['@EVA:{"tool":"web.search","query":"明天的天气"}'],proposal,user_text="查明天天气"))
        self.assertEqual(proposal["tool"], "web.search")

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
