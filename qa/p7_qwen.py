"""P7 native baseline. The controller supplies an isolated, already running Engine.
No startup, files, networking, host tools or production session are used here.
"""
from contextlib import closing
import time

from planner_route import TokenLimit
from qa.decode_metrics import measure

TOKENS = 512
CONTEXT = 8192


class _CheckedTokenizer:
    """Reject over-budget input before Engine.stream can silently drop old turns."""
    def __init__(self, tokenizer):
        self.tokenizer = tokenizer

    def encode(self, text):
        encoded = self.tokenizer.encode(text)
        if len(encoded.ids) > CONTEXT - TOKENS:
            raise ValueError("P7 input exceeds context budget")
        return encoded

    def decode(self, tokens):
        return self.tokenizer.decode(tokens)


def native_completion(engine, messages, *, seconds, clock=time.monotonic):
    """Match p7_dialog.messages and SSE visible-text accounting, with native timing.

    The outer Windows Job deadline remains mandatory for a blocking pipe read.
    Use only with an exclusive worker. No sampling controls are exposed by GEN.
    """
    if not 0 < seconds <= 90 or not isinstance(messages, list) or len(messages) % 2 != 1:
        raise ValueError("invalid P7 request")
    for index, msg in enumerate(messages):
        if (not isinstance(msg, dict) or set(msg) != {"role", "content"}
                or msg["role"] != ("assistant" if index % 2 else "user")
                or not isinstance(msg["content"], str) or not msg["content"].strip()):
            raise ValueError("unexpected P7 message")

    chunks = []
    reason = "stop"
    first = None
    original = engine.tok
    # Resource sampling is window-wide. Avoid invoking nvidia-smi between turns.
    with measure(engine, lambda proc: None, gpu=lambda: None, clock=clock) as trace:
        start = clock()
        engine.tok = _CheckedTokenizer(original)
        try:
            with closing(engine.stream("off", "", messages[:-1], messages[-1]["content"],
                                       max_tokens=TOKENS)) as stream:
                for chunk in stream:
                    now = clock()
                    if now >= start + seconds:
                        raise TimeoutError("generation_deadline")
                    if first is None and chunk.strip():
                        first = now
                        trace["_received"] = now
                    chunks.append(chunk)
        except TokenLimit:
            reason = "length"
        finally:
            engine.tok = original
        end = clock()
        if end >= start + seconds:
            raise TimeoutError("generation_deadline")

    stages = trace.get("generation_stages", [])
    answer = "".join(chunks)
    empty = not answer.strip()
    usable = not empty and reason == "stop"
    metrics = dict(stream_complete=True, finish_reason=reason, empty=empty, usable=usable,
                   elapsed_ms=round((end-start)*1000, 3),
                   first_visible_ms=None if first is None else round((first-start)*1000, 3),
                   prompt_tokens=stages[0]["input_tokens"] if len(stages)==1 else None,
                   completion_tokens=trace["protocol_tokens"], cache_state="unknown",
                   decode_tokens_s=trace["decode_tokens_s"], first_complete_tool_ms=None,
                   transport="polystrata_gen", effort="off", temperature=None)
    return answer if usable else "", metrics
