import unittest

from plan_review_port import host_note


class PlanNoteTests(unittest.TestCase):
    def test_show_suggestion_once_without_repeating_focus(self):
        focus = dict(title="A", reason="first", kind="task", refs=[])
        step = dict(title="B", reason="second")
        daily = dict(summary="today", focus=[focus], steps=[focus, step, step])
        text = host_note(dict(daily=daily, progress=""))
        self.assertEqual(text.count("first"), 1)
        self.assertEqual(text.count("second"), 1)
