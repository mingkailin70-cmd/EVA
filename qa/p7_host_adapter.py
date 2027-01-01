"""Text-only Engine interface for an isolated P7 host worker.

The worker owns startup, listener authentication via p7_window.identify, the
Windows Job, temporary databases and teardown. Never start or attach an engine
here. Use inference_port.ModelPort(adapter, limit, None) in the isolated host.
Both arms buffer until a clean stop; backend first-visible is not client TTFT.
"""
from contextlib import closing
import math
import re
import threading
import time

from inference_port import ModelInput
from planner_route import TokenLimit
from qa.decode_metrics import measure
from qa.p7_qwen import CONTEXT, TOKENS, _CheckedTokenizer
from qa.sse_telemetry import local_completion


class HostAdapter:
    def __init__(self, *, proc, deadline, native=None, port=None, key=None):
        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            raise ValueError("invalid window deadline")
        if native is None:
            if (type(port) is not int or not 1024 <= port <= 65535 or port == 38117
                    or type(key) is not str or not re.fullmatch("[0-9a-f]{64}", key)):
                raise ValueError("invalid isolated listener")
        elif port is not None or key is not None or native.proc is not proc:
            raise ValueError("ambiguous engine")
        self.model = "qwen" if native is not None else "neutrino-2"
        self.proc, self.deadline = proc, deadline
        self._native, self._port, self._key = native, port, key
        self._closed = threading.Event()
        self._flight = threading.Lock()
        self.calls = []

    @classmethod
    def neutrino(cls, port, key, proc, deadline):
        return cls(proc=proc, deadline=deadline, port=port, key=key)

    @classmethod
    def qwen(cls, engine, deadline):
        return cls(proc=engine.proc, deadline=deadline, native=engine)

    def ready(self):
        return (not self._closed.is_set() and time.monotonic() < self.deadline
                and self.proc is not None and self.proc.poll() is None
                and (self._native is None or
                     self._native.proc is self.proc and self._native.ready()))

    @property
    def status(self):
        return "ready" if self.ready() else "offline"

    def shutdown(self):
        # Never take over process ownership from the outer window controller.
        self._closed.set()

    def _check(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError("generation_deadline")
        if not self.ready():
            raise OSError("isolated backend unavailable")

    def _qwen(self, profile, history, user, tokens, record):
        engine = self._native
        original = engine.tok
        chunks = []
        first = None
        limited = False
        with measure(engine, lambda _: None, gpu=lambda: None) as trace:
            started = time.monotonic()
            engine.tok = _CheckedTokenizer(original)
            try:
                with closing(engine.stream("off", profile, history, user, max_tokens=tokens)) as parts:
                    for piece in parts:
                        self._check()
                        if first is None and piece.strip():
                            first = time.monotonic()
                            trace["_received"] = first
                        chunks.append(piece)
            except TokenLimit:
                # GEN drains a length-limited reply; preserve timing, never its text.
                limited = True
            finally:
                engine.tok = original
        stages = trace.get("generation_stages", [])
        record.update(first_visible_ms=None if first is None else round((first-started)*1000,3),
                      prompt_tokens=stages[0]["input_tokens"] if len(stages)==1 else None,
                      completion_tokens=trace["protocol_tokens"])
        if limited:
            raise TokenLimit()
        return "".join(chunks)

    def _neutrino(self, profile, history, user, tokens, record):
        # The worker must set EVA_ENGINE_ASSETS before engine is first imported.
        from engine import clean
        messages = [{"role":"system","content":clean(profile)}]
        messages.extend({"role":m["role"],"content":clean(m["content"])} for m in history)
        messages.append({"role":"user","content":clean(user)})
        self._check()
        text, meta = local_completion(self._port, self.model, messages, key=self._key,
                                      tokens=tokens, seconds=min(90, self.deadline-time.monotonic()))
        for k in ("first_visible_ms","prompt_tokens","completion_tokens"):
            value = meta.get(k)
            if type(value) in (int,float) and math.isfinite(value) and value >= 0:
                record[k] = value
        if meta.get("finish_reason") == "length":
            raise TokenLimit()
        if (meta.get("usable") is not True or meta.get("stream_complete") is not True
                or meta.get("finish_reason") != "stop" or meta.get("invalid_fields")
                or type(meta.get("prompt_tokens")) is not int or not 0 < meta["prompt_tokens"] <= CONTEXT-TOKENS
                or type(meta.get("completion_tokens")) is not int or not 0 < meta["completion_tokens"] <= tokens):
            raise ValueError("invalid isolated completion")
        return text

    def stream(self, effort, profile, history, user, *, image=None, max_tokens=3072):
        if image is not None:
            raise ValueError("text-only comparison")
        request = ModelInput(effort, profile, tuple((m["role"],m["content"]) for m in history),
                             user, max_tokens)
        history = [dict(role=role,content=content) for role,content in request.history]
        if not self._flight.acquire(blocking=False):
            raise RuntimeError("concurrent generation")
        start = time.monotonic()
        tokens = min(TOKENS, max_tokens)
        record = dict(model=self.model, requested_effort=effort, effort="off",
                      temperature=None if self._native is not None else 0, max_tokens=tokens,
                      outcome="error")
        try:
            self._check()
            complete = self._qwen if self._native is not None else self._neutrino
            text = complete(profile, history, user, tokens, record)
            self._check()
            if not isinstance(text,str) or not text.strip():
                raise ValueError("empty completion")
            record["outcome"] = "stop"
        except TokenLimit:
            record["outcome"] = "length"
            raise
        except TimeoutError:
            self.shutdown()
            record["outcome"] = "timeout"
            raise
        finally:
            record["elapsed_ms"] = round((time.monotonic()-start)*1000,3)
            self.calls.append(record)
            self._flight.release()
        yield text
