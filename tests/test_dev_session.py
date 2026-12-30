import json
from pathlib import Path
import tempfile
import unittest

from qa.dev_session import completed, SCOPE
from qa.model_window import exclusive


class Checkpoints(unittest.TestCase):
    suite = [("a","first","one"),("a","second",None),("b","third",None)]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self,name,ids):
        rows=[dict(revision="v",scope=SCOPE)]
        for index in ids:
            _,q,expected=self.suite[index-1]
            rows.append(dict(id=index,q=q,expected=expected,actual=None,status="done"))
        path=self.root/name
        path.write_text("\n".join(map(json.dumps,rows)),encoding="utf8")
        return path

    def test_never_merge_partial_groups(self):
        first=self.write("first",[1])
        second=self.write("second",[2,3])
        self.assertEqual(set(completed(self.suite,"v",[first,second])),{3})
        third=self.write("third",[1,2])
        rows=completed(self.suite,"v",[first,second,third])
        self.assertEqual(set(rows),{1,2,3})
        self.assertNotEqual(rows[1]["expected"],rows[1]["actual"])

    def test_no_duplicate_or_revision_drift(self):
        path=self.write("log",[1,2])
        with self.assertRaises(ValueError):
            completed(self.suite,"v",[path,path])
        with self.assertRaises(ValueError):
            completed(self.suite,"other",[path])

    def test_replay_does_not_erase_failure(self):
        from qa.dev_session import route_history
        partial = self.write("z",[1])
        full = self.write("a",[1,2])
        lines = full.read_text("utf8").splitlines()
        lines[1] = json.dumps(dict(json.loads(lines[1]),actual="one"))
        full.write_text("\n".join(lines),encoding="utf8")
        attempts = []
        selected = completed(self.suite,"v",[partial,full],attempts=attempts)
        report = route_history(self.suite,attempts,selected)
        self.assertEqual(report["failed_turns"],[1])
        self.assertEqual(report["complete_without_observed_failure"],1)
        self.assertEqual(report["repeated_attempts"],1)
        self.assertEqual(report,route_history(self.suite,list(reversed(attempts)),selected))
        attempts.extend([dict(id=3,status="error"),dict(id=4,status="error")])
        report = route_history(self.suite,attempts,selected)
        self.assertEqual(report["incomplete_turns"],[3])
        self.assertEqual(report["errors"],1)
        self.assertNotIn("first",json.dumps(report))

    def test_group_budget(self):
        from qa.native_chat_batch import group_fits
        self.assertFalse(group_fits(self.suite,1,11))
        self.assertTrue(group_fits(self.suite,1,12))
        self.assertTrue(group_fits(self.suite,2,4))
        self.assertFalse(group_fits(self.suite,3,5))

    def test_calendar_checks_are_independent_of_route(self):
        from datetime import date
        from qa.native_chat_batch import date_audit, EXPECTED_SCOPES, FOLLOWUPS
        from qa.dev_session import date_summary
        from chat_capabilities import DATED
        self.assertEqual(set(EXPECTED_SCOPES),{i for i,r in enumerate(FOLLOWUPS,1) if r[2] in DATED})
        day=date(2026,12,27)
        card=dict(query="下周",dateLabel="2026-12-28 至 2027-01-03",draftToken="new")
        self.assertEqual(date_audit("下周",day,card,"old"),"matched")
        self.assertEqual(date_audit("下周",day,card,"new"),"invalid_card")
        self.assertEqual(date_audit("未来7天",day,card,None),"wrong_scope")
        self.assertEqual(date_audit("今天",day,dict(card,query="今天"),None),"wrong_date")
        keys=list(EXPECTED_SCOPES)
        report=date_summary({keys[0]:dict(date_audit="matched"),keys[1]:dict(date_audit="wrong_date"),keys[2]:{}})
        self.assertEqual(report["matched"],1)
        self.assertEqual(report["failed_ids"],keys[1:3])
        self.assertEqual(report["missing_ids"],keys[3:])

    def test_continuity_needs_server_acceptance_and_clean_history(self):
        from qa.dev_session import conversation_checks
        first=dict(id=1,status="done",actual="one",draft_attached=False,draft_accepted=False,
                   fresh_card=True,entries_changed=False,date_audit="matched")
        second=dict(first,id=2,actual=None,draft_attached=True,draft_accepted=True,fresh_card=False)
        def report(row, previous=()):
            return conversation_checks(self.suite,{1:first,2:row},[*previous,first,row],{1})
        self.assertEqual(report(second)["clean_groups"],1)
        clarified=dict(second,draft_attached=False,draft_accepted=False,
                       clarification_attached=True,clarification_accepted=True)
        self.assertEqual(report(clarified)["clean_groups"],0)
        self.assertEqual(report(clarified)["clarification_accepted"],1)
        self.assertEqual(report(clarified)["draft_accepted"],0)
        stale=dict(second,draft_accepted=False)
        self.assertEqual(report(stale)["missing_context_ids"],[2])
        for prior in (stale,dict(first,date_audit="wrong_scope"),dict(second,entries_changed=True),
                      dict(first,fresh_card=False),dict(id=1,status="error")):
            self.assertEqual(report(second,[prior])["clean_groups"],0)
        self.assertEqual(report(second,[dict(id=4,status="error")])["clean_groups"],1)

    def test_one_controller(self):
        lock=self.root/"controller.lock"
        with exclusive(lock):
            with self.assertRaises(RuntimeError):
                with exclusive(lock):
                    self.fail()
        with exclusive(lock):
            pass
