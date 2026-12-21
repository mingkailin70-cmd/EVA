import unittest
from datetime import datetime, time, timedelta
from plan import Span, Task, propose

def d(s):
    return datetime.fromisoformat("2026-12-21T" + s + ":00+08:00")

def span(a,b):
    return Span(d(a),d(b))

class Planning(unittest.TestCase):
    def call(self, **kw):
        args=dict(now=d("09:30"),until=d("18:00"),tasks=[],availability=[span("10:00","14:00")],busy=[])
        args.update(kw)
        return propose(**args)
    def test_running_task_blocks_higher_priority(self):
        running=Task("running",60,planned=span("09:15","10:15"))
        high=Task("high",30,priority=9,planned=span("10:00","10:30"))
        result=self.call(tasks=[high,running])
        self.assertEqual([c["task_id"] for c in result["changes"]],["high"])
        self.assertEqual(result["changes"][0]["to"]["start"],d("10:15").isoformat())

    def test_move_conflict_with_adjacent_boundary(self):
        r=self.call(tasks=[Task("a",30,planned=span("10:15","10:45"))],busy=[span("10:00","11:00")])
        self.assertEqual(r["changes"][0]["to"],{"start":d("11:00").isoformat(),"end":d("11:30").isoformat()})
    def test_completed_preserved_by_id_and_fixed(self):
        r=self.call(tasks=[Task("done",60,planned=span("10:00","11:00"),done=True),Task("free",30)])
        self.assertEqual(r["completed_preserved"],["done"])
        self.assertEqual([c["task_id"] for c in r["changes"]],["free"])
        self.assertEqual(r["changes"][0]["to"]["start"],d("11:00").isoformat())
    def test_do_not_move_valid_existing_slot_for_new_high_priority(self):
        r=self.call(tasks=[Task("p",60,planned=span("10:00","11:00")),Task("high",60,priority=9)])
        self.assertEqual([c["task_id"] for c in r["changes"]],["high"])
        self.assertEqual(r["changes"][0]["to"]["start"],d("11:00").isoformat())
    def test_overdue_and_current_deadline(self):
        r=self.call(tasks=[Task("late",40,due=d("09:00")),Task("due",30,due=d("10:20"))])
        self.assertEqual([c["task_id"] for c in r["changes"]],["late"])
        self.assertEqual({(a["task_id"],a["kind"]) for a in r["advisories"]},{("late","overdue"),("due","no_conflict_free_slot")})
    def test_overnight_quiet_and_advisory_deferral(self):
        n=datetime.fromisoformat("2026-12-21T23:30:00+08:00")
        u=n+timedelta(hours=12)
        r=self.call(now=n,until=u,availability=[Span(n,u)],tasks=[Task("m",30)],quiet=(time(22),time(8)))
        self.assertTrue(r["quiet_now"])
        self.assertEqual(r["advisory_delivery"],"defer")
        self.assertEqual(r["changes"][0]["to"]["start"],"2026-12-22T08:00:00+08:00")
    def test_unknown_availability_not_inferred(self):
        r=self.call(tasks=[Task("x",30)],availability=[])
        self.assertEqual(r["changes"],[])
        self.assertEqual(r["advisories"][0]["kind"],"no_registered_window")
    def test_overlap_and_determinism(self):
        tasks=[Task("z",60),Task("a",60),Task("b",30)]
        busy=[span("10:00","10:30"),span("10:20","10:45")]
        a=self.call(tasks=tasks,busy=busy)
        b=self.call(tasks=list(reversed(tasks)),busy=list(reversed(busy)))
        self.assertEqual(a,b)
        pairs=[x["to"] for x in a["changes"]]
        self.assertTrue(all(p["end"]<=q["start"] for p,q in zip(pairs,pairs[1:])))
    def test_reject_duplicate_id_and_naive(self):
        with self.assertRaisesRegex(ValueError,"duplicate"):
            self.call(tasks=[Task("a",1),Task("a",2)])
        with self.assertRaisesRegex(ValueError,"explicit_offset"):
            self.call(now=d("09:30").replace(tzinfo=None))
    def test_in_progress_slot_is_not_changed(self):
        r=self.call(tasks=[Task("active",60,planned=span("09:15","10:15")),Task("new",30)])
        self.assertEqual([c["task_id"] for c in r["changes"]],["new"])
        self.assertEqual(r["changes"][0]["to"]["start"],d("10:15").isoformat())

if __name__ == "__main__":
    unittest.main()
