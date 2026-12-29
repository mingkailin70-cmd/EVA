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

    def test_one_controller(self):
        lock=self.root/"controller.lock"
        with exclusive(lock):
            with self.assertRaises(RuntimeError):
                with exclusive(lock):
                    self.fail()
        with exclusive(lock):
            pass
