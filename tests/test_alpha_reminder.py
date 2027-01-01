from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from reminder_intents import BEIJING, SHIFT, parse, shift


class DraftTimeCorrection(TestCase):
    now = datetime(2026, 12, 31, 15, 30, tzinfo=timezone.utc)
    due = datetime(2027, 1, 2, 10, 45, 55, tzinfo=BEIJING)
    title = "核对 3.2 版，带 A/B 表"

    def test_calendar_and_clock_have_distinct_anchors(self):
        for text, expected in [
            ("请帮我把提醒时间改成明天下午三点半，内容不变。", "2027-01-01 15:30:00"),
            ("改到后天 00:15", "2027-01-02 00:15:00"),
            ("改为上午九点一刻", "2027-01-02 09:15:00"),
            ("调整到 18:40", "2027-01-02 18:40:00"),
        ]:
            with self.subTest(text=text):
                self.assertIsNone(parse(text, self.now))
                self.assertIsNotNone(SHIFT.fullmatch(text))
                due, title = shift(text, self.due.astimezone(timezone.utc), self.title, self.now)
                self.assertEqual(due.strftime("%Y-%m-%d %H:%M:%S"), expected)
                self.assertEqual(title, self.title)

    def test_clock_only_keeps_local_date_after_midnight_shift(self):
        shifted, title = shift("推迟半小时", datetime(2027, 1, 1, 23, 55, tzinfo=BEIJING),
                               self.title, self.now)
        corrected, _ = shift("改到 08:00", shifted.astimezone(timezone.utc), title, self.now)
        self.assertEqual(corrected, datetime(2027, 1, 2, 8, tzinfo=BEIJING))

    def test_refuses_stale_ambiguous_or_mixed_edits(self):
        for text in ("别改到明天九点", "改到明天九点吗", "改到周五或者周六",
                     "改成每天下午四点", "改到明天九点，改标题", "解释「改到后天十点」"):
            self.assertIsNone(shift(text, self.due, self.title, self.now))
        for text in ("改到今天十点", "改成明天25:01", "改为晚上十二点"):
            with self.assertRaises(ValueError, msg=text):
                shift(text, self.due, self.title, self.now)
        with self.assertRaises(ValueError):
            shift("改到后天十点", self.now, self.title, self.now)

    def test_chat_rotates_verified_card_without_model_or_write(self):
        import server
        from chat_capabilities import PendingDrafts
        handler = object.__new__(server.Handler)
        handler.output = lambda data, **kw: json.loads(data.splitlines()[-1])
        with TemporaryDirectory() as folder, patch.object(server, "DB", Path(folder)/"synthetic.sqlite"), \
                patch.object(server, "DRAFTS", PendingDrafts()), \
                patch.object(server, "model_port", side_effect=AssertionError("unexpected model access")):
            server.initialize()
            owner = "synthetic-alpha"
            first = handler.chat(dict(session=owner, text="明天上午九点提醒我核对清单"))["toolProposal"]
            turn = handler.chat(dict(session=owner, text="改成后天 14:20", draftToken=first["draftToken"]))
            self.assertTrue(turn["draftAccepted"])
            second = turn["toolProposal"]
            self.assertTrue(second["query"].endswith(" 14:20:00 核对清单"))
            third = handler.chat(dict(session=owner, text="提前半小时", draftToken=second["draftToken"]))["toolProposal"]
            self.assertEqual(third["query"], second["query"].replace("14:20:00", "13:50:00"))
            with server.closing(server.connect()) as db:
                epoch = server.session_memory.epoch(db, owner)
                self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 0)
            for old in (first, second):
                self.assertIsNone(server.DRAFTS.consume(owner, old["draftToken"], epoch))
            self.assertEqual(server.DRAFTS.consume(owner, third["draftToken"], epoch)["query"], third["query"])
