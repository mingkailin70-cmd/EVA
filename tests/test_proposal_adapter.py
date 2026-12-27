import copy
import unittest

from qa.proposal_adapter import build_review

def demo_input():
    def s(day,a,b):
        return {"start":f"2026-12-{day:02d}T{a}:00+08:00","end":f"2026-12-{day:02d}T{b}:00+08:00"}
    return {
        "now":"2026-12-21T09:30:00+08:00","until":"2026-12-28T21:00:00+08:00",
        "availability":[s(22,"19:00","20:00"),s(24,"18:00","18:45"),s(27,"14:00","14:45")],
        "busy":[s(22,"19:00","19:15")],"quiet":["22:00","08:00"],
        "tasks":[
            {"id":"review.done","minutes":30,"done":True,"planned":s(20,"13:00","13:30")},
            {"id":"review.one","minutes":45,"priority":9,"due":"2026-12-22T21:00:00+08:00","planned":s(22,"19:00","19:45")},
            {"id":"review.two","minutes":45,"priority":7,"due":"2026-12-24T21:00:00+08:00"},
            {"id":"review.three","minutes":45,"priority":6,"due":"2026-12-27T16:00:00+08:00"},
            {"id":"review.optional","minutes":60},
        ],
    }

class Envelope(unittest.TestCase):
    def test_three_sessions_completed_retained_and_known_conflict_avoided(self):
        r=build_review(demo_input())
        self.assertEqual(r["schema"],"eva.plan.preview.v1")
        self.assertEqual(r["status"],"proposal_only")
        self.assertEqual({x["task_id"]:x["after"]["start"] for x in r["proposed"]},{
            "review.one":"2026-12-22T19:15:00+08:00","review.two":"2026-12-24T18:00:00+08:00",
            "review.three":"2026-12-27T14:00:00+08:00"})
        reasons={x["task_id"]:x["reason"] for x in r["unchanged"]}
        self.assertEqual(reasons,{"review.done":"completed_protected","review.optional":"no_conflict_free_slot"})
        self.assertTrue(all(x["before"]==x["after"] for x in r["unchanged"]))
    def test_no_availability_never_infers_slots(self):
        x=demo_input(); x["availability"]=[]
        r=build_review(x)
        self.assertEqual(r["proposed"],[])
        self.assertTrue(all(n["reason"]=="no_registered_window" for n in r["unchanged"] if n["task_id"]!="review.done"))
    def test_same_revision_for_reordered_input(self):
        x=demo_input(); r=build_review(x)
        for key in ("tasks","availability","busy"):
            x[key].reverse()
        self.assertEqual(r,build_review(x,expected_input_revision=r["input_revision"]))
    def test_stale_review_when_busy_changes(self):
        x=demo_input(); old=build_review(x)
        x["busy"][0]["end"]="2026-12-22T19:16:00+08:00"
        r=build_review(x,expected_input_revision=old["input_revision"])
        self.assertEqual(r["status"],"stale_input")
        self.assertNotEqual(r["input_revision"],old["input_revision"])
        self.assertEqual(r["proposed"]+r["unchanged"]+r["advisories"],[])
    def test_explicit_time_is_in_revision_and_keeps_it_read_only(self):
        x=demo_input(); y=copy.deepcopy(x); old=build_review(x)
        self.assertEqual(x,y)
        x["now"]="2026-12-21T09:31:00+08:00"
        self.assertEqual(build_review(x,expected_input_revision=old["input_revision"])["status"],"stale_input")
    def test_unknown_fields_are_rejected(self):
        x=demo_input(); x["auto_apply"]=True
        with self.assertRaisesRegex(ValueError,"invalid_fields"):
            build_review(x)
    def test_use_option_defaults_without_revision_change(self):
        x=demo_input(); prior=build_review(x)
        task=x["tasks"][-1]; task.update(done=False,priority=0,planned=None,due=None)
        self.assertEqual(build_review(x),prior)
    def test_malformed_revision_rejected(self):
        with self.assertRaisesRegex(ValueError,"invalid_expected_revision"):
            build_review(demo_input(),expected_input_revision="approved")

if __name__=="__main__":
    unittest.main()
