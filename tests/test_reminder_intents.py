import unittest
from datetime import datetime, timezone
from reminder_intents import parse


class Intents(unittest.TestCase):
    now = datetime(2026, 12, 14, 9, 5, tzinfo=timezone.utc)

    def test_valid(self):
        cases = {
            "明天下午两点提醒我拿快递": ("2026-12-15 14:00", "拿快递"),
            "半小时后提醒我关火": ("2026-12-14 17:35", "关火"),
            "十五分钟后提醒我喝水": ("2026-12-14 17:20", "喝水"),
            "今晚十点半提醒我复盘": ("2026-12-14 22:30", "复盘"),
            "后天 00:10 提醒我备份": ("2026-12-16 00:10", "备份"),
            "明天上午十点十五分提醒我开会": ("2026-12-15 10:15", "开会"),
        }
        for text, expected in cases.items():
            due, title = parse(text, self.now)
            self.assertEqual((due.strftime("%Y-%m-%d %H:%M"), title), expected)

    def test_reject_invalid(self):
        for text in ("今天上午八点提醒我出门", "今晚上24点提醒我吃饭", "零分钟后提醒我吃饭"):
            with self.assertRaises(ValueError, msg=text): parse(text, self.now)

    def test_ignore_quotes_and_recurrence(self):
        for text in ("把「半小时后提醒我关火」翻译成英文", "每天晚上十点提醒我复盘", "提醒我吃饭"):
            self.assertIsNone(parse(text, self.now))

    def test_shift_preview(self):
        from reminder_intents import shift
        due, title = parse("明天零点一刻提醒我记录温度", self.now)
        earlier, kept = shift("提前半小时", due, title, self.now)
        self.assertEqual((earlier.strftime("%d %H:%M"), kept), ("14 23:45", "记录温度"))
        later, kept = shift("推迟两天，内容不变", due, title, self.now)
        self.assertEqual((later.strftime("%d %H:%M"), kept), ("17 00:15", title))
        for text in ("不要提前半小时", "延后一小时再发给同事", "推迟两天吗"):
            self.assertIsNone(shift(text, due, title, self.now))
        for text in ("提前一天", "延后零分钟", "推迟八天"):
            with self.assertRaises(ValueError):
                shift(text, due, title, self.now)

    def test_request_order(self):
        for text in ("请帮我设置一个提醒：后天 14:20，提交预算", "后天14:20，帮我提醒我提交预算",
                     "提醒我后天下午两点二十分 提交预算"):
            due, title = parse(text, self.now)
            self.assertEqual((due.strftime("%d %H:%M"), title), ("16 14:20", "提交预算"))
        for text in ("不提醒我明天九点 开会", "设置提醒：明天九点 或十点出发",
                     "添加提醒：明天九点 到十一点培训", "提醒我半小时后 喝水？",
                     "提醒我半小时后 喝水，明天再提醒我运动", "解释一下提醒我半小时后 喝水"):
            self.assertIsNone(parse(text, self.now), text)

    def test_chat_replaces_card_without_writing(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import server
        from chat_capabilities import PendingDrafts
        handler = object.__new__(server.Handler)
        handler.output = lambda data, **kw: json.loads(data.splitlines()[-1])["toolProposal"]
        with tempfile.TemporaryDirectory() as folder, patch.object(server, "DB", Path(folder)/"temp.sqlite"), \
                patch.object(server, "DRAFTS", PendingDrafts()):
            server.initialize()
            owner = "synthetic"
            first = handler.chat(dict(session=owner, text="添加提醒：明天23:45，记录水位"))
            second = handler.chat(dict(session=owner, text="延后半小时", draftToken=first["draftToken"]))
            self.assertTrue(second["query"].endswith(" 00:15:00 记录水位"))
            with server.closing(server.connect()) as db:
                epoch = server.session_memory.epoch(db, owner)
                self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 0)
            self.assertIsNone(server.DRAFTS.consume(owner, first["draftToken"], epoch))
            self.assertEqual(server.DRAFTS.consume(owner, second["draftToken"], epoch)["query"], second["query"])

    def test_named_fields_in_any_order(self):
        from itertools import permutations
        for order in permutations(("请创建一个提醒","时间：后天早上七点半","标题为“带水壶”")):
            due,title=parse("；".join(order),self.now)
            self.assertEqual((due.strftime("%d %H:%M"),title),("16 07:30","带水壶"))
        due,title=parse("我最近事情多，帮我添加提醒吧。半小时后，内容写成「收衣服」。",self.now)
        self.assertEqual((due.strftime("%H:%M"),title),("17:35","收衣服"))

    def test_incomplete_or_ambiguous_fields(self):
        for text in ("设置提醒，明天九点，标题为甲，内容为乙",
                     "设置提醒，明天九点，后天九点，事项为读书",
                     "我不需要，设置提醒，明天九点，内容为收件",
                     "翻译，设置提醒，明天九点，标题为收件",
                     "设置提醒，明天九点，标题为「收件",
                     "设置提醒，明天九点，标题为读书，算了",
                     "我每天锻炼，添加提醒，半小时后，事项为出门"):
            self.assertIsNone(parse(text,self.now),text)

    def test_punctuation_inside_title(self):
        for title in ("拿包，关窗；锁门", "确认清单。带票！", "A,B"):
            due, actual=parse(f"设个提醒，标题为「{title}」，明天六点",self.now)
            self.assertEqual(actual,title)
        self.assertIsNone(parse("设个提醒，标题为「关窗，锁门」，明天六点，取消",self.now))
