import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qa import p7_comparison as c


class Comparison(unittest.TestCase):
    def setUp(self):
        self.groups = [dict(id="A", runner="qa.blind_chat", turns=["one"]),
                       dict(id="B", runner="qa.native_chat_batch --receipts", turns=["two"]),
                       dict(id="C", runner="qa.blind_chat", turns=["three","four"])]
        self.rows = [dict(id=g["id"], metrics=dict(usable=True)) for g in self.groups]
        self.grades = [dict(id="A", status="pass"), dict(id="B", status="unscored_host")]

    def test_missing_and_partial_not_failure(self):
        self.assertEqual(c.classify(self.groups, self.rows[:2], 2, self.grades),
                         {"A":"通过","B":"宿主未验","C":"缺测"})
        self.assertEqual(c.classify(self.groups, self.rows, 2, self.grades)["C"],"进行中")
        self.assertEqual(c.classify(self.groups, self.rows+[self.rows[-1]], 2, self.grades)["C"],"待评")

    def test_host_not_scorable(self):
        self.grades[-1]["status"]="pass"
        with self.assertRaises(RuntimeError):
            c.classify(self.groups, self.rows, 2, self.grades)

    def test_reject_partial_and_invalid_pass(self):
        with self.assertRaises(RuntimeError):
            c.classify(self.groups, self.rows, 3, self.grades+[dict(id="C", status="pass")])
        self.rows[0]["metrics"]["usable"]=False
        with self.assertRaises(RuntimeError):
            c.classify(self.groups, self.rows, 2, self.grades)

    def test_common_denominator_only(self):
        self.assertEqual(c.pair_counts(dict(a="通过",b="失败",d="通过"),
                                       dict(a="缺测",b="通过",d="待评")),(1,0,1))

    def test_digest_prefix_and_model_binding(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            raw=json.dumps(dict(matrix=c.p7_window.DIGEST, sha=c.digest(b"A\n"), turns=1,
                                grades=self.grades[:1])).encode()
            path=root/"score.json"
            path.write_bytes(raw)
            spec=("test",path.name,c.digest(raw),"matrix","sha","turns","grades")
            with patch.object(c,"SCORES",[spec]):
                key=("test","cfg")
                self.assertIn(key,c.verified_scores(root,{key:b"A\nB\n"}))
                for ledgers in ({key:b"B\n"}, {("other","cfg"):b"A\n"}, {key:b"A\n",("test","cfg2"):b"A\n"}):
                    with self.assertRaises(RuntimeError):
                        c.verified_scores(root,ledgers)
                path.write_bytes(raw+b" ")
                with self.assertRaises(RuntimeError):
                    c.verified_scores(root,{key:b"A\n"})
