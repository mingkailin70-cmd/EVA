"""Synthetic P7 audit and native scheduling, with no model process."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from qa import p7_window as w
from qa.p7_dialog import scope
from qa.p7_report import audit, distribution


class MatrixAudit(unittest.TestCase):
    def setUp(self):
        self.groups=[dict(id="a",runner="qa.blind_chat",turns=["one","two"]),
                     dict(id="b",runner="qa.native_chat_batch --receipts",turns=["three"])]
        self.row=dict(id="a",turn=0,matrix=w.DIGEST,model="qwen",tokens=512,
                      window="pilot-"+"a"*16,reply="",metrics=dict(usable=False,timeout=True),
                      **scope(self.groups[0]))

    def test_unobserved_not_fast_or_correct(self):
        report,_=audit(self.groups,[self.row],"qwen")
        lane=report["lanes"]["text_only"]
        self.assertEqual((lane["timeout"],lane["unattempted_turns"]),(1,1))
        self.assertEqual(report["lanes"]["receipt_required"]["started_groups"],0)
        self.assertIsNone(report["measured"]["elapsed_ms"]["p50"])
        self.assertEqual(distribution([2,4,3,1,None]),dict(n=4,p50=2,p95=4))

    def test_reject_cross_configuration_and_false_success(self):
        for change in [dict(model="other"),dict(turn=1),dict(tokens=1024),dict(matrix="other"),
                       dict(host_required=True),dict(metrics=dict(usable=True,timeout=True))]:
            with self.assertRaises(ValueError):
                audit(self.groups,[dict(self.row,**change)],"qwen")

    def test_native_resume_only_same_group_history(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"ledger.jsonl"
            previous=dict(self.row,reply="answer",metrics=dict(usable=True,stream_complete=True,finish_reason="stop"))
            path.write_text(json.dumps(previous)+"\n",encoding="utf8")
            with patch.object(w,"matrix_path",return_value=path),patch.object(w,"frozen",return_value=self.groups),                  patch("qa.p7_qwen.native_completion",side_effect=TimeoutError) as call:
                info=w.screen(Path(tmp)/self.row["window"],"qwen",None,None,time.monotonic()+70,native=object())
            self.assertTrue(info["timed_out"])
            self.assertEqual([m["content"] for m in call.call_args.args[1]],["one","answer","two"])
            self.assertEqual([(g["id"],r) for g,r in w.pending(self.groups,path)],[("b",[])])
            report,_=audit(self.groups,list(map(json.loads,path.read_text().splitlines())),"qwen")
            self.assertEqual(report["lanes"]["text_only"]["all_turns_usable_groups"],0)

    def test_prior_configuration_prevents_service_stop(self):
        from contextlib import nullcontext
        with TemporaryDirectory() as tmp:
            lab=Path(tmp)
            results=lab/"results"
            results.mkdir()
            (results/("qwen-512-"+"a"*64+".jsonl")).write_text("existing")
            with patch.object(w,"LAB",lab),patch.object(w,"exclusive",return_value=nullcontext()),                  patch.object(w,"frozen",return_value=self.groups),patch.object(w.subprocess,"check_output",return_value=b""),                  patch.object(w,"execute") as execute:
                with self.assertRaisesRegex(RuntimeError,"prior configuration"):
                    w.launch("screen-qwen")
                execute.assert_not_called()
