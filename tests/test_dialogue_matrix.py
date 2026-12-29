import io
import json
from pathlib import Path
import tempfile
import time
import unittest

from qa.dialogue_matrix import Matrix


class Client:
    def __init__(self, fail=None):
        self.requests = []
        self.fail = fail

    def open(self, req, timeout):
        self.requests.append(json.loads(req.data))
        if self.fail == len(self.requests):
            raise TimeoutError()
        return io.BytesIO(b'{"text":"ok"}\n{"done":true,"firstMs":20}\n')


class MatrixTest(unittest.TestCase):
    def test_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"log.json"
            first = Matrix(path)
            client = Client(19)
            first.run(client,"http://localhost",time.monotonic()+80,"test")
            self.assertEqual(len(first.done),17)
            self.assertEqual(client.requests[-1]["session"],client.requests[-2]["session"])
            second = Matrix(path)
            retry = Client()
            second.run(retry,"http://localhost",time.monotonic()+80,"test")
            self.assertEqual(len(retry.requests),28)
            self.assertNotEqual(client.requests[-1]["session"],retry.requests[-1]["session"])
            result = Matrix(path).summary()
            self.assertEqual(result["failed_attempts"],1)
            totals = result["coverage"]["all"]
            self.assertEqual((totals["done"],totals["missing"],totals["verified"]),(31,109,0))
            with self.assertRaises(ValueError):
                second.record(first.history[0])
            path.write_text(path.read_text(encoding="utf8").replace('"ok"','"bad"'),encoding="utf8")
            with self.assertRaises(ValueError):
                Matrix(path)

    def test_expired(self):
        with tempfile.TemporaryDirectory() as tmp:
            matrix = Matrix(Path(tmp)/"log.json")
            client = Client()
            matrix.run(client,"http://localhost",time.monotonic(),"test")
            self.assertFalse(client.requests)
            self.assertFalse(matrix.path.exists())

    def test_wrong_proposal_not_retried(self):
        class Wrong(Client):
            def open(self,req,timeout):
                return io.BytesIO(b'{"text":"x"}\n{"done":true,"toolProposal":{"tool":"test"}}\n')
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"log.json"
            Matrix(path).run(Wrong(),"http://localhost",time.monotonic()+80,"test")
            later=Matrix(path)
            client=Client()
            later.run(client,"http://localhost",time.monotonic()+80,"test")
            self.assertFalse(client.requests)
            self.assertEqual(later.remaining,0)
            self.assertEqual(len(later.failed),31)
            self.assertEqual(later.summary()["coverage"]["all"]["error"],31)
            self.assertFalse(later.done)

    def test_interruption_retry_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"log.json"
            matrix=Matrix(path)
            key=next(iter(matrix.selected))
            record=dict(id=key,status="error",error="TimeoutError",retryable=True,turns=[])
            matrix.record(record)
            self.assertNotIn(key,matrix.failed)
            Matrix(path).record(record)
            later=Matrix(path)
            self.assertIn(key,later.failed)
            with self.assertRaises(ValueError):
                later.record(record)

    def test_streaming_deadline(self):
        from qa.decode_metrics import read_events
        with self.assertRaises(TimeoutError):
            read_events([b'{"text":"part"}',b'{"done":true}'],0,iter([1,1,2]).__next__,deadline=2)
