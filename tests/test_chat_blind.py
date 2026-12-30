"""Offline synthetic checks. Never start a native engine."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from qa.blind_chat import Blind


class Isolation(unittest.TestCase):
    def test_database_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k:v for k,v in os.environ.items() if not k.startswith("EVA_")}
            env.update(EVA_DB=str(Path(tmp)/"sandbox.db"), EVA_NO_MODEL="1")
            subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", """
from qa.blind_chat import *
from urllib.request import build_opener, ProxyHandler
import server, io, os
tmp = Path(os.environ["EVA_DB"]).parent
source = tmp/"test.jsonl"
source.write_text(json.dumps(dict(id="a",turns=["待办：synthetic_marker","我的待办"]))+"\\n"+
                  json.dumps(dict(id="b",turns=["我的待办"])), encoding="utf8")
output = io.StringIO()
runner = Blind(source, output)
runner.run_isolated(server, build_opener(ProxyHandler({})), tmp, time.monotonic()+20)
assert runner.completed == 2
rows = [json.loads(s) for s in output.getvalue().splitlines()]
assert "synthetic_marker" in rows[1]["answer"]
assert "synthetic_marker" not in rows[2]["answer"]
"""], env=env, check=True, timeout=30)

    def test_clarification_replacement_and_discard(self):
        bodies=[]
        replies=iter([
            b'{"text":"hidden"}\n{"replaceText":true,"text":"ask"}\n{"done":true,"clarificationToken":"private"}\n',
            b'{"done":true,"draftAccepted":true,"toolProposal":{"draftToken":"next-secret"}}\n',
            b'{"text":"revoked"}\n{"discard":true,"error":"stop"}\n'])
        class Client:
            def open(self,request,timeout):
                bodies.append(json.loads(request.data))
                return io.BytesIO(next(replies))
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"synthetic.jsonl"
            source.write_text('{"id":"s","turns":["a","b","c","d"]}')
            output=io.StringIO()
            runner=Blind(source,output)
            runner.group(Client(),"http://localhost",time.monotonic()+10,"s",runner.groups["s"],"secret")
            records=list(map(json.loads,output.getvalue().splitlines()))
            self.assertEqual([r.get("draftToken") for r in bodies],[None,"private","next-secret"])
            self.assertEqual(records[0]["answer"],"ask")
            self.assertTrue(records[0]["replaced"])
            self.assertEqual(records[1]["priorContext"],"clarification")
            self.assertTrue(records[1]["contextAccepted"])
            self.assertEqual(records[2]["status"],"incomplete")
            for term in ("hidden","private","next-secret","revoked"):
                self.assertNotIn(term,output.getvalue())

    def test_unconfirmed_draft(self):
        class Client:
            def open(self, request, timeout):
                bodies.append(json.loads(request.data))
                return io.BytesIO(b'{"done":true,"toolProposal":{"draftToken":"private"}}\n')
        bodies = []
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"test.jsonl"
            source.write_text('{"id":"a","turns":["a","b"]}')
            output = io.StringIO()
            runner = Blind(source, output)
            self.assertTrue(runner.group(Client(), "http://localhost", time.monotonic()+10,
                                         "a", runner.groups["a"], "secret"))
            self.assertNotIn("draftToken", bodies[0])
            self.assertEqual(bodies[1]["draftToken"], "private")
            self.assertNotIn("private", output.getvalue())
