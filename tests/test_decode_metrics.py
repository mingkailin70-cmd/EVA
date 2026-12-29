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
