"""Run actual native prompt framing over memory-only pipes. No model or service."""
import io
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from engine import Engine
from qa.p7_qwen import native_completion
from qa.p7_dialog import messages


class NativeBaseline(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()
        self.tok = self.engine.tok = Mock()
        self.tok.encode.return_value = SimpleNamespace(ids=[1, 2, 3])
        self.tok.decode.side_effect = lambda ids: " " if ids == [1] else "好"
        self.proc = self.engine.proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"T 1\nT 2\nDONE\n"))
        self.proc.poll.return_value = 0
        self.input = messages({"runner":"qa.blind_chat", "turns":["第一句","第二句"]}, ["前一答"])

    def test_native_framing(self):
        answer, info = native_completion(self.engine, self.input, seconds=20)
        self.assertEqual(self.proc.stdin.getvalue(), b"GEN 512 1,2,3\n")
        prompt = self.tok.encode.call_args.args[0]
        self.assertIn("Reasoning effort is set to off.", prompt)
        self.assertLess(prompt.index("第一句"), prompt.index("前一答"))
        self.assertLess(prompt.index("前一答"), prompt.index("第二句"))
        self.assertEqual(answer, " 好")
        self.assertTrue(info["usable"])
        self.assertEqual((info["prompt_tokens"], info["completion_tokens"]), (3, 2))
        self.assertIsNotNone(info["first_visible_ms"])
        self.assertIs(self.engine.tok, self.tok)
        self.assertNotIn("line", vars(self.engine))

    def test_length_and_empty_do_not_continue(self):
        for body, reason in ((b"T 2\n"*512, "length"), (b"T 1\n", "stop"), (b"", "stop")):
            self.proc.stdout = io.BytesIO(body+b"DONE\n")
            answer, info = native_completion(self.engine, self.input, seconds=20)
            self.assertEqual((answer, info["usable"], info["finish_reason"]), ("", False, reason))

    def test_invalid_and_overlong_never_submitted(self):
        for bad in ([], self.input[:-1], [{"role":"system","content":"x"}], [{**self.input[0], "tool_calls":[]}]):
            with self.assertRaises(ValueError):
                native_completion(self.engine, bad, seconds=20)
        self.tok.encode.return_value.ids = range(7681)
        with self.assertRaisesRegex(ValueError, "context budget"):
            native_completion(self.engine, self.input, seconds=20)
        self.assertEqual(self.proc.stdin.getvalue(), b"")
        self.assertIs(self.engine.tok, self.tok)

    def test_deadline_and_broken_pipe_restore_hooks(self):
        with self.assertRaises(TimeoutError):
            native_completion(self.engine, self.input, seconds=.5, clock=iter(range(12)).__next__)
        self.engine.proc = self.proc
        self.proc.stdout = io.BytesIO(b"ERR broken\n")
        with self.assertRaises(OSError):
            native_completion(self.engine, self.input, seconds=20)
        self.assertIs(self.engine.tok, self.tok)
        self.assertNotIn("on_prompt_submitted", vars(self.engine))
