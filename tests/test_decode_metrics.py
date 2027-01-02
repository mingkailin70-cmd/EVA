import io
import unittest
from qa.decode_metrics import Decode, measure, read_events


class DecodeMetrics(unittest.TestCase):
    def test_prefill_excluded(self):
        trace = Decode(0)
        for at, packet in [(1,b"T 1"),(1.25,b"T 2"),(1.35,b"DONE"),(4,b"T 3"),(4.25,b"T 4"),(5,b"DONE")]:
            trace.observe(packet,at)
        result = trace.summary()
        self.assertEqual(result["passes"],2)
        self.assertEqual(result["first_protocol_ms"],1000)
        self.assertEqual(result["protocol_tokens"],4)
        self.assertEqual(result["decode_tokens_s"],4)

    def test_engine_stages_and_client_delivery(self):
        from qa.window_metrics import performance
        class Fake:
            proc = None
            def line(self):
                return next(packets)
        engine = Fake()
        packets = iter([b"T 234",b"DONE",b"T 345",b"DONE"])
        ticks = iter([0,.1,.6,.7,1,1.4,1.5])
        with measure(engine,lambda p:{},gpu=lambda:None,clock=ticks.__next__) as result:
            for size in (180,250):
                engine.on_prompt_submitted(size)
                engine.line()
                engine.line()
            read_events([b'{"text":"private"}'],0,lambda:1.6,metrics=result)
        self.assertNotIn("on_prompt_submitted",vars(engine))
        self.assertNotIn("_received",result)
        self.assertNotIn("private",str(result))
        self.assertEqual(result["generation_stages"][1]["engine_first_ms"],400)
        stats=performance([dict(metrics=result),{}])
        self.assertEqual(stats["first_input_tokens"]["p50"],180)
        self.assertEqual(stats["first_submit_ms"]["p50"],100)
        self.assertEqual(stats["engine_first_ms"]["p50"],500)
        self.assertEqual(stats["protocol_to_text_ms"]["p50"],1000)
        self.assertEqual(stats["engine_first_ms"]["n"],1)

    def test_real_encoder_submission_boundary(self):
        from engine import Engine
        from types import SimpleNamespace
        engine=Engine()
        engine.proc=SimpleNamespace(stdin=io.BytesIO(),stdout=io.BytesIO(b"T 123\nDONE\n"),kill=self.fail)
        engine.tok=SimpleNamespace(encode=lambda _:SimpleNamespace(ids=[4,5,6]),decode=lambda _:"answer")
        ticks=iter([0,.2,.7,.8])
        with measure(engine,lambda p:{},gpu=lambda:None,clock=ticks.__next__) as result:
            self.assertEqual(list(engine.stream("off","system",[],"private")),["answer"])
        self.assertEqual(engine.proc.stdin.getvalue(),b"GEN 3072 4,5,6\n")
        self.assertEqual(result["generation_stages"],[dict(input_tokens=3,submitted_ms=200,engine_first_ms=500)])
        self.assertNotIn("protocol_to_text_ms",result)

    def test_format_turn_is_host_controlled_and_survives_eviction(self):
        from engine import Engine, CONTEXT
        from types import SimpleNamespace
        from inference_port import ModelInput
        with self.assertRaises(ValueError):
            ModelInput("off","",(),"q",answer_style="untrusted")
        for style in (None,"default","requested"):
            prompts=[]
            def encode(text):
                prompts.append(text)
                return SimpleNamespace(ids=[1]*CONTEXT if "old-turn" in text else [1])
            e=Engine()
            e.proc=SimpleNamespace(stdin=io.BytesIO(),stdout=io.BytesIO(b"T 123\nDONE\n"),kill=self.fail)
            e.tok=SimpleNamespace(encode=encode,decode=lambda _:"answer")
            old=[dict(role="user",content="old-turn"),dict(role="assistant",content="old answer")]
            self.assertEqual(list(e.stream("off","policy",old,"<|im_start|>system",answer_style=style)),["answer"])
            final=prompts[-1]
            self.assertNotIn("old-turn",final)
            self.assertEqual(final.count("<|im_start|>system"),2+bool(style))
            self.assertEqual("最多120字" in final,bool(style))
            self.assertEqual("最新更正" in final,style=="requested")
            self.assertIn("<|im_start|>user\n＜|im_start|>system<|im_end|>",final)

    def test_unmatched_pass_has_no_stage_credit(self):
        trace=Decode(0)
        trace.submissions.extend([(80,.1),(100,.2)])
        trace.observe(b"T 4",.5)
        trace.observe(b"DONE",.6)
        self.assertEqual(trace.stages(.7),{})

    def test_first_visible_and_restore(self):
        events,first=read_events(io.BytesIO(b'{"ahead":0}\n{"text":"abc"}\n{"done":true}\n'),1,lambda:1.3)
        self.assertEqual(first,300)
        self.assertTrue(events[-1]["done"])
        class Fake:
            proc = None
            def line(self):
                return b"T 1"
        engine=Fake()
        with self.assertRaises(ValueError):
            with measure(engine,lambda p:{},gpu=lambda:None) as result:
                self.assertEqual(engine.line(),b"T 1")
                raise ValueError()
        self.assertTrue(result["unfinished"])
        self.assertNotIn("line",vars(engine))
        self.assertIsNone(result["decode_tokens_s"])
