from datetime import datetime
from unittest import TestCase

import day_plan
import life


class PlanMidnightBoundary(TestCase):
    def test_rounding_cannot_move_deadline_to_tomorrow(self):
        self.assertIsNone(day_plan._window(datetime(2026,12,27,23,59,30,tzinfo=life.BJ), []))

    def test_last_full_twenty_minutes_and_one_second_late(self):
        now=datetime(2026,12,27,21,40,tzinfo=life.BJ)
        self.assertEqual(day_plan._window(now, []), '21:40\u201322:00')
        self.assertIsNone(day_plan._window(now.replace(second=1), []))

    def test_daytime_floor_stays_seven(self):
        now=datetime(2026,12,27,6,59,59,tzinfo=life.BJ)
        self.assertEqual(day_plan._window(now, []), '07:00\u201307:20')
