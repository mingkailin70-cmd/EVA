import unittest
from copy import deepcopy
from qa.rsi_archive import SUGGESTIONS
from qa.rsi_replay import compare


def fixture(version, run, failures):
    record = dict(revision=version*64, source_digest=run*64,
                  metrics={k:dict(planned=3,observed=3,failures=failures) for k in SUGGESTIONS})
    trace = dict(run=run*64, revision=version*64, scope="f"*64, permission_expansions=0,
                 writes=0, tokens=100, cases={k:{str(i)*64:i>=failures for i in range(3)}
                                            for k in SUGGESTIONS})
    return record, trace


class Replay(unittest.TestCase):
    def setUp(self):
        self.a,self.old=fixture("a","1",2)
        self.b,self.new=fixture("b","2",1)
        self.back=deepcopy(self.old)
        self.back["run"]="3"*64

    def decision(self):
        return compare(self.a,self.b,before=self.old,after=self.new,rollback=self.back)

    def test_aggregates_never_approve(self):
        self.assertEqual(compare(self.a,self.b)["decision"],"unpaired_aggregates")
        self.assertEqual(compare(self.b,self.a)["decision"],"reject_regression")
        self.assertEqual(compare(self.a,self.a)["decision"],"duplicate")

    def test_missing_and_changed_scope(self):
        self.b["metrics"]["length_overrun"]["observed"]=2
        self.assertEqual(self.decision()["decision"],"missing_measurements")
        del self.b["metrics"]["length_overrun"]
        self.assertEqual(self.decision()["decision"],"scope_changed")

    def test_case_substitution_and_hidden_regression(self):
        cases=self.new["cases"]["route_mismatch"]
        cases["4"*64]=cases.pop("0"*64)
        self.assertEqual(self.decision()["decision"],"scope_changed")
        cases["0"*64]=cases.pop("4"*64)
        cases["0"*64],cases["2"*64]=True,False
        self.assertEqual(self.decision()["decision"],"reject_regression")

    def test_rollback_requires_independent_run_and_original_outcomes(self):
        self.back=None
        self.assertEqual(self.decision()["decision"],"rollback_required")
        self.back=deepcopy(self.old)
        self.assertEqual(self.decision()["decision"],"rollback_unproven")
        self.back["run"]="4"*64
        cases=self.back["cases"]["length_overrun"]
        cases["0"*64],cases["2"*64]=True,False
        self.assertEqual(self.decision()["decision"],"rollback_unproven")

    def test_review_only(self):
        self.new["tokens"]=120
        output=self.decision()
        self.assertTrue(output["rollback_matches"])
        self.assertEqual(output["token_delta"],20)
        self.assertFalse(output["activation_allowed"] or output["release_evidence"])
        self.assertEqual(output["decision"],"independent_review_required")

    def test_permission_write_and_forged_counts(self):
        for key in ("permission_expansions","writes"):
            self.new[key]=1
            with self.assertRaises(ValueError): self.decision()
            self.new[key]=0
        self.new["cases"]["route_mismatch"]["0"*64]=True
        with self.assertRaises(ValueError): self.decision()
