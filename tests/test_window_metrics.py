from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock

from qa.passage_checks import PassageChecks
from qa.window_metrics import routing, performance
from inference_port import ModelInput


class Acceptance(unittest.TestCase):
    def test_no_credit_for_broken_abstention_or_wrong_source(self):
        with TemporaryDirectory() as tmp:
            service=Mock()
            service.ModelInput=ModelInput
            port=service.model_port.return_value
            port.complete_idle.side_effect=[
                '{"answer":"S-917","sources":[1]}',
                'not json',
                '{"answer":"K-472","sources":[2]}']
            checks=PassageChecks(tmp,"v")
            checks.run(service,time.monotonic()-1,lambda:nullcontext({}))
            self.assertEqual(checks.summary()["missing"],3)
            checks.run(service,time.monotonic()+60,lambda:nullcontext({}))
            self.assertEqual(checks.summary(),dict(planned=3,attempted=3,exact_matches=1,missing=0))
            self.assertEqual(checks.records["missing"]["reply"]["state"],"invalid")
            for call in port.complete_idle.call_args_list:
                request=call.args[1]
                self.assertFalse(request.history)
                self.assertEqual(set(json.loads(request.user)),{"question","passages"})
            PassageChecks(tmp,"v").run(service,time.monotonic()+60,lambda:nullcontext({}))
            self.assertEqual(port.complete_idle.call_count,3)
            with self.assertRaises(ValueError):
                PassageChecks(tmp,"other")

    def test_no_mixing_or_missing_as_zero(self):
        rows=[dict(expected="web.search",actual=None,client_first_ms=20200,
                   effort=["off","high"],text="private"),
              dict(expected=None,actual="tasks.list",client_first_ms=300,metrics=dict(gpu_after=None))]
        report=routing(rows)
        self.assertEqual(report["wrong_or_missing_tool"],1)
        self.assertEqual(report["unexpected_proposals"],1)
        self.assertEqual(report["expected_direct"]["client_first_ms"]["p95"],300)
        self.assertEqual(report["expected_tool"]["escalations"],1)
        self.assertEqual(report["expected_direct"]["effort_observed"],0)
        self.assertEqual(performance([])["decode_tokens_s"],{"n":0})
        self.assertNotIn("private",json.dumps(report))
