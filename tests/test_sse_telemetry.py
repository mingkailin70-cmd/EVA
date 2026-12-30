import unittest
from qa.sse_telemetry import SSETelemetry


def choice(delta=None, reason=None):
    return {"choices": [{"index": 0, "delta": delta or {}, "finish_reason": reason}]}


class Tests(unittest.TestCase):
    def test_stream_transport(self):
        import json
        from qa.sse_telemetry import read_completion
        def run(reason, end=True):
            chunks=[choice({"reasoning_content":"private"}),choice({"content":"ok"}),
                    choice({},reason),{"choices":[],"usage":{"completion_tokens":5}}]
            data=[b"data: "+json.dumps(v).encode() for v in chunks]
            if end:
                data.append(b"data: [DONE]")
            return read_completion(data,0,1,clock=lambda:0.25)
        answer,metrics=run("stop")
        self.assertEqual((answer,metrics["completion_tokens"]),("ok",5))
        self.assertEqual(run("length")[0],"")
        self.assertEqual(run("stop",False)[0],"")
        with self.assertRaises(TimeoutError):
            read_completion([b"data: [DONE]"],0,1,clock=lambda:1)

    def test_empty_choices_usage_and_reasoning(self):
        r = SSETelemetry(1, llama_b13718=True)
        r.observe(choice({"reasoning_content": "reason"}), 1.1)
        r.observe(choice({"content": " "}), 1.2)
        r.observe(choice({"content": "visible"}), 1.3)
        r.observe(choice(reason="stop"), 1.4)
        r.observe({"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 10},
                   "timings": {"cache_n": 100, "prompt_n": 20, "predicted_n": 10}}, 1.45)
        s = r.finish(1.5, stream_complete=True)
        self.assertEqual((s["first_visible_ms"], s["elapsed_ms"]), (300, 500))
        self.assertEqual((s["prompt_tokens"], s["completion_tokens"], s["cache_n"], s["prompt_n"],
                          s["predicted_n"], s["cache_state"]), (120, 10, 100, 20, 10, "reused"))
        self.assertTrue(s["stream_complete"])
        self.assertNotIn("visible", repr(r.__dict__).replace("_first_text", ""))

    def test_tool_only_requires_host_confirmation(self):
        r = SSETelemetry(0, llama_b13718=True)
        r.observe(choice({"tool_calls": [{"function": {"arguments": "partial"}}]}), 1)
        r.observe(choice({"tool_calls": [{"function": {"arguments": "complete"}}]}), 2,
                  verified_tool_call=True)
        r.observe(choice(reason="tool_calls"), 3)
        r.observe({"choices": [], "timings": {"cache_n": 0}}, 3.1)
        s = r.finish(4, stream_complete=True)
        self.assertIsNone(s["first_visible_ms"])
        self.assertEqual(s["first_complete_tool_ms"], 2000)
        self.assertEqual(s["cache_state"], "no_reuse")
        r = SSETelemetry(0)
        r.observe(choice({"tool_calls": [{"index": 0}]}), 1)
        r.observe(choice(reason="tool_calls"), 2)
        self.assertIsNone(r.finish(3, stream_complete=True)["first_complete_tool_ms"])

    def test_missing_unknown_and_conflict(self):
        r = SSETelemetry(0, llama_b13718=True)
        r.observe(choice(reason="length"), 1)
        r.observe({"choices": [], "usage": {"prompt_tokens": 12}, "timings": {"cache_n": True}}, 2)
        r.observe({"choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 0},
                   "timings": {"cache_n": 7, "predicted_n": -1}}, 3)
        s = r.finish(4, stream_complete=True)
        self.assertEqual(s["finish_reason"], "length")
        self.assertEqual(s["completion_tokens"], 0)
        for k in ("prompt_tokens", "cache_n", "prompt_n", "predicted_n"):
            self.assertIsNone(s[k])
        self.assertEqual(s["invalid_fields"], ["cache_n", "predicted_n", "prompt_tokens"])
        r = SSETelemetry(0)
        r.observe(choice(reason="stop"), 1)
        r.observe({"choices": [], "timings": {"cache_n": 42}}, 2)
        self.assertEqual(r.finish(3, stream_complete=True)["cache_state"], "unknown")

    def test_error_incomplete_invalid_clock(self):
        r = SSETelemetry(0)
        r.observe(choice({"content": "visible"}), 1)
        with self.assertRaises(ValueError):
            r.observe(choice(), .1)
        r.observe({"error": {"message": "secret error"}}, 2)
        r.observe({"choices": [], "usage": {"prompt_tokens": 12}}, 3)
        s = r.finish(4, stream_complete=True)
        self.assertFalse(s["stream_complete"])
        self.assertIsNone(s["prompt_tokens"])
        self.assertNotIn("secret", repr(r.__dict__))
        with self.assertRaises(RuntimeError):
            r.finish(5, stream_complete=True)
        r = SSETelemetry(0)
        r.observe(choice(reason="stop"), 1)
        self.assertFalse(r.finish(2, stream_complete=False)["stream_complete"])


if __name__ == "__main__":
    unittest.main()
