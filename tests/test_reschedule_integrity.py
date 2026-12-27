from contextlib import closing
from datetime import datetime,timedelta,timezone
from unittest import TestCase

import life
import reschedule
from tests import test_move_lifecycle


class TargetIntegrity(TestCase):
    def setUp(self):
        self.f=test_move_lifecycle.MoveLifecycle()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.now=self.f.now

    def test_missing_target_link_cannot_create_new_move_ticket(self):
        ids=self.f.goal(1,None,None)
        self.f.write("DELETE FROM goal_steps WHERE entry_id=?",(ids[-1],))
        before=self.f.snapshot()
        with self.assertRaises(ValueError):self.f.review(1)
        self.assertEqual(before,self.f.snapshot())

    def test_unzoned_target_refused_instead_of_guessed_offset(self):
        eid=self.f.goal(1,None)[0]
        self.f.write("UPDATE entries SET due='2026-12-26T06:00:00' WHERE id=?",(eid,))
        with self.assertRaises(ValueError):self.f.review(1)

    def test_existing_ticket_rejected_after_target_progress_or_source_loss(self):
        ids=self.f.goal(1,None,None)
        preview=self.f.review(1)
        self.assertTrue(preview['token'])
        self.f.write("DELETE FROM goal_steps WHERE entry_id=?",(ids[-1],))
        before=self.f.snapshot()
        with self.assertRaises(ValueError):self.f.confirm(preview['token'])
        self.assertEqual(before,self.f.snapshot())
        with self.assertRaises(ValueError):self.f.confirm(preview['token'])

    def test_valid_target_avoids_absolute_busy_slots_without_other_titles(self):
        eid=self.f.goal(1,None)[0]
        self.f.goal(2,(self.now+timedelta(minutes=1)).astimezone(timezone.utc))
        self.f.write("UPDATE entries SET content='OTHER_SYNTHETIC_NAME' WHERE id NOT IN (?)",(eid,))
        before=self.f.snapshot()
        preview=self.f.review(1)
        self.assertEqual(len(preview['items']),1)
        item=preview['items'][0]
        self.assertEqual(item['id'],eid)
        self.assertIsNone(item['before'])
        self.assertEqual(item['reason'],'not_scheduled')
        self.assertGreaterEqual(datetime.fromisoformat(item['due']),self.now+timedelta(minutes=31))
        self.assertNotIn('OTHER_SYNTHETIC_NAME',repr(preview))
        self.assertEqual(before,self.f.snapshot())
        self.assertTrue(self.f.cancel(preview['token'])['cancelled'])
        self.assertEqual(before,self.f.snapshot())
