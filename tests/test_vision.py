import io
import threading
import unittest
from unittest.mock import Mock, patch

import engine
import vision_local
from inference_port import ModelPort


class Vision(unittest.TestCase):
    def test_invalid_image(self):
        with self.assertRaises(ValueError), vision_local.encode(b"invalid"):
            self.fail()

    def test_cancel_before_encoding(self):
        stop = threading.Event()
        stop.set()
        self.assertEqual(list(vision_local.read_screen(None, stop, b"", "读图")), [])

    def test_local_protocol(self):
        model = engine.Engine()
        model.status = "ready"
        model.proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"T 1\nDONE\n"))
        model.proc.poll.return_value = None
        model.tok = Mock()
        model.tok.token_to_id.return_value = 248056
        model.tok.encode.return_value.ids = [248056, 248056, 12]
        model.tok.decode.return_value = "样例"
        port = ModelPort(model, threading.Lock(), None)
        with patch("vision_local.encode") as encode:
            encode.return_value.__enter__.return_value = ("view.bin", 2)
            text = list(vision_local.read_screen(port, threading.Event(), b"fixture", "读图"))
        self.assertEqual(text, ["样例"])
        self.assertEqual(model.tok.encode.call_args.args[0].count("<|image_pad|>"), 2)
        self.assertEqual(model.proc.stdin.getvalue(), b"GENI 3072 image_pad=248056 view.bin 248056,248056,12\n")
