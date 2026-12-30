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

    def test_one_controller(self):
        lock=self.root/"controller.lock"
        with exclusive(lock):
            with self.assertRaises(RuntimeError):
                with exclusive(lock):
                    self.fail()
        with exclusive(lock):
            pass
