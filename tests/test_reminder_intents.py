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
