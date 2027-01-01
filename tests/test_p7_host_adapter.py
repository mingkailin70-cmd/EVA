"""In-memory native pipes and captured HTTP requests, never start or contact a backend."""
import io
import json
import threading
import time
import unittest
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock, patch

import chat_capabilities
from engine import Engine
from eva_queue import GenerationQueue, Busy
from inference_port import ModelInput, ModelPort
from planner_route import TokenLimit
from qa.p7_host_adapter import HostAdapter


class Adapter(unittest.TestCase):
    def setUp(self):
        self.proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"T 9\nDONE\n"))
        self.proc.poll.return_value = None
        self.deadline=time.monotonic()+40
        self.key="e"*64
        self.remote=HostAdapter.neutrino(41234,self.key,self.proc,self.deadline)
        self.native=Engine()
        self.native.proc=self.proc
        self.native.status="ready"
        self.native.tok=Mock()
        self.native.tok.encode.return_value=SimpleNamespace(ids=[1,2,3])
        self.native.tok.decode.return_value="答案"
        self.local=HostAdapter.qwen(self.native,self.deadline)
        self.request=ModelInput("low","私密提示",(("user","历史"),("assistant","答复")),"本轮")
        patcher=patch("http.client.HTTPConnection")
        self.http=patcher.start()
        self.addCleanup(patcher.stop)
        self.conn=self.http.return_value

    def reply(self, text, *, finish="stop", end=True):
        response=self.conn.getresponse.return_value.__enter__.return_value
        response.status=200
        response.headers=Message()
        response.headers["Content-Type"]="text/event-stream"
        frame=dict(choices=[dict(index=0,delta=dict(content=text),finish_reason=finish)],
                   usage=dict(prompt_tokens=24,completion_tokens=3))
        response.__iter__.return_value=[b"data: "+json.dumps(frame).encode()]+([b"data: [DONE]"] if end else [])

    def result(self, adapter):
        port=ModelPort(adapter,threading.Lock(),None)
        return port.complete_idle(GenerationQueue(),self.request)

    def test_real_port_and_identical_request(self):
        self.reply("答案")
        self.assertEqual(self.result(self.local),self.result(self.remote))
        self.assertEqual(self.proc.stdin.getvalue(),b"GEN 512 1,2,3\n")
        prompt=self.native.tok.encode.call_args.args[0]
        self.assertIn("Reasoning effort is set to off.",prompt)
        self.assertEqual(self.http.call_args.args,("127.0.0.1",41234))
        body=json.loads(self.conn.request.call_args.args[2])
        self.assertEqual(body["max_tokens"],512)
        self.assertEqual(body["model"],"neutrino-2")
        self.assertEqual([x["role"] for x in body["messages"]],["system","user","assistant","user"])
        contents=[x["content"] for x in body["messages"]]
        self.assertEqual(contents,["私密提示","历史","答复","本轮"])
        self.assertEqual(sorted(contents,key=prompt.index),contents)
        for a in (self.local,self.remote):
            self.assertEqual((a.calls[0]["outcome"],a.calls[0]["effort"]),("stop","off"))
            for secret in (*contents,self.key,"答案"):
                self.assertNotIn(secret,repr(a.calls))

    def test_host_proposal_is_only_a_proposal(self):
        proposal={}
        self.reply('@EVA:{"tool":"web.search","query":"机械结构"}')
        port=ModelPort(self.remote,threading.Lock(),None)
        list(chat_capabilities.route_stream(port.stream(threading.Event(),lambda:self.request),proposal))
        self.assertEqual(proposal["tool"],"web.search")
        self.assertEqual(self.conn.request.call_count,1)
        self.assertNotIn("receipt",proposal)

    def test_truncated_frame_never_admitted(self):
        self.reply('@EVA:{"tool":"web.search","query":"文字"}',finish="length")
        self.proc.stdout=io.BytesIO(b"T 9\n"*3+b"DONE\n")
        for a in (self.local,self.remote):
            stream=a.stream("off","",[],"x",max_tokens=3)
            with self.assertRaises(TokenLimit): next(stream)
            self.assertEqual(a.calls[0]["outcome"],"length")
            self.assertEqual(a.calls[0]["completion_tokens"],3)
        self.assertTrue(self.proc.stdin.getvalue().startswith(b"GEN 3 "))
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["max_tokens"],3)

    def test_incomplete_or_dead_backend(self):
        self.reply("部分",end=False)
        with self.assertRaises(ValueError): self.result(self.remote)
        self.proc.poll.return_value=1
        for a in (self.local,self.remote):
            with self.assertRaises(Busy): self.result(a)
        self.assertEqual(self.conn.request.call_count,1)

    def test_expired_and_replaced_workers(self):
        expired=HostAdapter.neutrino(41234,self.key,self.proc,time.monotonic()-1)
        with self.assertRaises(TimeoutError): list(expired.stream("off","",[],"q"))
        self.native.proc=Mock()
        with self.assertRaises(Busy): self.result(self.local)
        self.http.assert_not_called()

    def test_context_must_not_be_silently_trimmed(self):
        self.native.tok.encode.return_value.ids=range(7681)
        with self.assertRaises(ValueError): self.result(self.local)
        self.assertEqual(self.proc.stdin.getvalue(),b"")
        metrics=dict(prompt_tokens=7681,completion_tokens=1,stream_complete=True,
                     usable=True,finish_reason="stop")
        with patch("qa.p7_host_adapter.local_completion",return_value=("answer",metrics)):
            with self.assertRaises(ValueError): self.result(self.remote)

    def test_deadline_and_close(self):
        with patch("qa.p7_host_adapter.local_completion",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError): self.result(self.remote)
        self.assertEqual(self.remote.calls[0]["outcome"],"timeout")
        self.assertFalse(self.remote.ready())
        self.local.shutdown()
        self.assertFalse(self.local.ready())
        self.proc.kill.assert_not_called()

    def test_scope_and_supplied_image_rejected(self):
        for port in (38117,0,True,65536):
            with self.assertRaises(ValueError):
                HostAdapter.neutrino(port,self.key,self.proc,self.deadline)
        for a in (self.local,self.remote):
            with self.assertRaises(ValueError):
                list(a.stream("off","",[],"x",image=b"x"))
            with self.assertRaises(ValueError):
                list(a.stream("off","",[dict(role="system",content="x")],"q"))
        self.http.assert_not_called()
        self.assertEqual(self.proc.stdin.getvalue(),b"")
