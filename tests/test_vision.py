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

    def test_page_binding(self):
        from eva_queue import GenerationQueue
        queue = GenerationQueue()
        url = "https://example.org/article"
        hit = dict(id="h", url=url)
        page = dict(request_id="new", article_url=url, channel="background_browser",
                    status="dom_unreadable", screen_region=dict(url=url, source_id="h", png=b"png"))
        create = lambda: vision_local.page_reader(queue, None, "s", "new", hit, "读取标题")
        read = create()
        accept = lambda *_: None
        with patch("vision_local.read_screen", return_value=["标题"]) as model:
            self.assertRaises(ValueError, read, dict(page, request_id="old"), accept)
            self.assertRaises(ValueError, read, dict(page, status="challenge"), accept)
            self.assertRaises(ValueError, read, dict(page, article_url=url+"2"), accept)
            self.assertEqual(read(page, accept), dict(status="done", observation="标题", sources=[]))
            self.assertRaises(ValueError, read, page, accept)
            cancelled = create()(page, lambda token, _: queue.cancel("s", token))
            self.assertEqual(cancelled["status"], "cancelled")
            model.assert_called_once()
