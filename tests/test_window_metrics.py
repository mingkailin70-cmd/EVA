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


class ResourceWindow(unittest.TestCase):
    def test_window_aggregates_without_payload_and_closes_on_failure(self):
        from qa import window_metrics as m
        from unittest.mock import patch
        import threading

        sampled = threading.Event()
        def fake(*args, **kwargs):
            sampled.set()
            return "0, 25, 3100, 21.4\n1, 30, 2500, [N/A]\nprivate, 1, 2, 3"

        with patch.object(m, "_host_sample", side_effect=[((10, 50), 100), ((20, 90), 200)]), \
             patch.object(m.subprocess, "check_output", side_effect=fake):
            with self.assertRaisesRegex(RuntimeError, "caller"):
                with m.resource_window(60) as stats:
                    self.assertTrue(sampled.wait(1))
                    raise RuntimeError("caller")
        self.assertEqual(stats["cpu_percent"], dict(n=1, mean=75, max=75))
        self.assertEqual(stats["ram_used_mib"], dict(n=2, mean=150, max=200))
        self.assertEqual(stats["devices"]["0"]["power_w"]["mean"], 21.4)
        self.assertEqual(stats["devices"]["1"]["power_w"], {"n": 0})
        self.assertEqual(stats["devices"]["1"]["used_mib"]["max"], 2500)
        self.assertNotIn("private", json.dumps(stats, allow_nan=False))

    def test_missing_hardware_and_invalid_numbers(self):
        from qa import window_metrics as m
        from unittest.mock import patch
        with patch.object(m.subprocess, "check_output", side_effect=FileNotFoundError):
            self.assertEqual(list(m._gpu_readings()), [])
        stat = {"n": 0}
        for value in ("N/A", None, "nan", "inf", -1):
            m._observe(stat, value)
        self.assertEqual(stat, {"n": 0})
        with self.assertRaises(ValueError):
            with m.resource_window(0):
                self.fail()


class Acceptance(unittest.TestCase):
    def test_mixed_report_is_bounded(self):
        from qa.window_metrics import mixed_counts
        counts = mixed_counts([dict(diagnostics=dict(failure="mixed_output",mixed_kind=value))
                               for value in ("leading_text",None,"private",[])])
        self.assertEqual(counts["unknown"],3)
        self.assertEqual(counts["leading_text"],1)
        self.assertNotIn("private",json.dumps(counts))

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

    def test_route_sources_require_agreeing_telemetry(self):
        local = dict(expected="agenda",actual="agenda",status="done",handler="local",
                     metrics=dict(passes=0,protocol_tokens=0,unfinished=False),effort=[],client_first_ms=8)
        model = dict(local,handler="model",effort=["off"],
                     metrics=dict(passes=1,protocol_tokens=22,unfinished=False),client_first_ms=900)
        legacy = dict(local)
        del legacy["handler"]
        rows = [local, model, dict(model,diagnostics=dict(failure="mixed_output")),
                dict(model,expected=None), legacy, dict(local,handler="model"),
                dict(model,metrics=dict(model["metrics"],unfinished=True)),
                dict(model,handler="private"),dict(local,metrics={})]
        report = routing(rows)["by_source"]
        self.assertEqual(report["local"]["turns"],1)
        self.assertEqual(report["local"]["tool_matches"],1)
        self.assertEqual(report["model"]["tool_trials"],2)
        self.assertEqual(report["model"]["tool_matches"],1)
        self.assertEqual(report["model"]["unexpected_proposals"],1)
        self.assertEqual(report["model"]["client_first_ms"]["p50"],900)
        self.assertEqual(report["unknown"]["turns"],5)
        self.assertNotIn("private",json.dumps(report))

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

    def test_reminder_check_requires_bound_time_and_no_write(self):
        from datetime import date
        from qa.native_chat_batch import reminder_audit
        from reminder_preview import describe
        day=date(2026,12,31)
        p=dict(tool="reminders.create",reminder=describe("2027-01-01 09:15 归还相机"))
        self.assertIsNone(reminder_audit(0,day,p,False,0))
        self.assertEqual(reminder_audit(1,day,p,True,0),"reminder_mismatch")
        p["reminder"]=describe("2027-01-01 10:00 归还相机")
        self.assertIsNone(reminder_audit(1,day,p,True,0))
        self.assertEqual(reminder_audit(1,day,p,False,0),"missing_draft")
        self.assertEqual(reminder_audit(2,day,p,True,0),"proposal_after_cancel")
        self.assertEqual(reminder_audit(2,day,{},True,1),"unexpected_write")
        self.assertIsNone(reminder_audit(2,day,{},True,0))

    def test_length_controls_independent_from_model_receipt(self):
        from qa.native_chat_batch import length_summary, LIMIT_CASES, FOLLOWUPS
        from response_length import limit
        for q,cap,_ in LIMIT_CASES:
            self.assertEqual(limit(q),cap)
        first=len(FOLLOWUPS)+1
        rows={first:dict(status="done",text="private"*4,
                         length_check=dict(withinLimit=True,chars=28,maxChars=20)),
              first+1:dict(status="done",text="15分钟2克",actual="tasks.list")}
        result=length_summary(rows)
        self.assertEqual(result["attempted"],2)
        a,b=result["checks"]
        self.assertFalse(a["within"] or a["consistent"])
        self.assertEqual(a["missing_terms"],3)
        self.assertTrue(b["within"])
        self.assertFalse(b["direct"])
        self.assertEqual(result["content_verified"],0)
        self.assertNotIn("private",json.dumps(result))

    def test_followup_shortening_counts_only_inside_completed_groups(self):
        from qa.window_metrics import conversation_brevity
        first=dict(q="再短一点",text="仍然没有历史")
        reply=dict(q="再短一点",text="长"*122)
        result=conversation_brevity([dict(status="done",turns=[first,reply]),
                                      dict(status="error",turns=[first,reply])])
        self.assertEqual((result["groups"],result["turns"],result["followup_turns"]),(1,2,1))
        self.assertEqual((result["requested"],result["within_target"]),(1,0))

    def test_brevity_recounts_visible_text(self):
        from qa.window_metrics import brevity
        rows=[dict(q="请简短回答，问题",text="长"*121,length_check=dict(targetChars=120,chars=3,withinTarget=True)),
              dict(q="介绍概念，简明回答",text="短文",length_check=dict(targetChars=120,chars=2,withinTarget=True)),
              dict(q="请简明回答，限五十字",text="短")]
        rows.append(dict(q="为什么会下雨",text="答",length_check=dict(style="default",targetChars=120,chars=1,withinTarget=True)))
        result=brevity(rows)
        self.assertEqual((result["default_applied"],result["default_within_target"],result["default_inconsistent"]),(1,1,0))
        self.assertEqual((result["requested"],result["within_target"],result["missing_or_inconsistent"]),(2,1,1))
