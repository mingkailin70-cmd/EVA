"""Optional QA-only reducer for one parsed OpenAI-compatible stream (n=1)."""
from math import isfinite

_COUNTS = {
    "usage": {"prompt_tokens": "prompt_tokens", "completion_tokens": "completion_tokens"},
    "timings": {"cache_n": "cache_n", "prompt_n": "prompt_n", "predicted_n": "predicted_n"},
}
_REASONS = frozenset(("stop", "length", "tool_calls", "function_call", "content_filter"))


class SSETelemetry:
    """Controller supplies monotonic seconds, decoded chunks and verified tool completion."""

    def __init__(self, start, *, llama_b13718=False):
        self._last = self._start = self._time(start)
        self._llama = llama_b13718 is True
        self._first_text = self._first_tool = self._reason = None
        self._values = dict.fromkeys(k for fields in _COUNTS.values() for k in fields)
        self._invalid = set()
        self._error = False
        self._closed = False

    @staticmethod
    def _time(value):
        if type(value) not in (int, float) or not isfinite(value):
            raise ValueError("invalid_timestamp")
        return value

    def _advance(self, now):
        if self._closed:
            raise RuntimeError("telemetry_closed")
        now = self._time(now)
        if now < self._last:
            raise ValueError("nonmonotonic_timestamp")
        self._last = now
        return round((now - self._start) * 1000, 3)

    def _merge(self, name, value):
        # 缺失/null是未知；明确非法或矛盾字段永久失效。
        if value is None or name in self._invalid:
            return
        previous = self._values[name]
        if type(value) is not int or value < 0 or (previous is not None and previous != value):
            self._invalid.add(name)
            self._values[name] = None
        else:
            self._values[name] = value

    def observe(self, chunk, now, *, verified_tool_call=False):
        elapsed = self._advance(now)
        if not isinstance(chunk, dict) or chunk.get("error") is not None:
            self._error = True
            return
        # 遥测先于 choices；空 choices 尾包仍可能带真实计数。
        for section, fields in _COUNTS.items():
            if section == "timings" and not self._llama:
                continue
            values = chunk.get(section)
            if values is None:
                continue
            if not isinstance(values, dict):
                for name in fields:
                    self._merge(name, False)
                continue
            for name in fields:
                self._merge(name, values.get(name))
        choices = chunk.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            self._error = True
            return
        if choices:
            choice = choices[0]
            if (not isinstance(choice, dict) or type(choice.get("index")) is not int
                    or choice["index"] != 0):
                self._error = True
                return
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                self._error = True
                return
            content = delta.get("content")
            if self._first_text is None and isinstance(content, str) and content.strip():
                self._first_text = elapsed
            reason = choice.get("finish_reason")
            if reason is not None:
                if (not isinstance(reason, str) or reason not in _REASONS
                        or (self._reason is not None and self._reason != reason)):
                    self._error = True
                else:
                    self._reason = reason
        # 工具完整性必须由宿主解析器明确验证，而非工具delta或finish_reason。
        if verified_tool_call is True and self._first_tool is None:
            self._first_tool = elapsed

    def finish(self, now, *, stream_complete):
        elapsed = self._advance(now)
        self._closed = True
        complete = stream_complete is True and not self._error and self._reason is not None
        values = {k: v if complete else None for k, v in self._values.items()}
        cached = values["cache_n"]
        return dict(
            stream_complete=complete, finish_reason=self._reason if complete else None,
            first_visible_ms=self._first_text, first_complete_tool_ms=self._first_tool,
            elapsed_ms=elapsed,
            cache_state="unknown" if cached is None else "reused" if cached else "no_reuse",
            invalid_fields=sorted(self._invalid), **values,
        )


def read_completion(lines, start, deadline, *, clock, llama_b13718=False):
    """仅用于隔离评测。保留用量尾包，不把推理、工具片段或中断当正文。"""
    import json
    meter = SSETelemetry(start, llama_b13718=llama_b13718)
    text = []
    complete = False
    size = 0
    for line in lines:
        now = clock()
        if now >= deadline:
            raise TimeoutError("generation_deadline")
        size += len(line)
        if size > 4 * 1024 * 1024:
            raise ValueError("stream_size")
        line = line.strip()
        if not line or line.startswith(b":"):
            continue
        if not line.startswith(b"data:"):
            raise ValueError("invalid_stream_frame")
        data = line[5:].strip()
        if data == b"[DONE]":
            complete = True
            break
        chunk = json.loads(data)
        meter.observe(chunk, now)
        if not isinstance(chunk, dict) or chunk.get("error") is not None:
            raise ValueError("backend_error")
        for item in chunk.get("choices", []):
            delta = item.get("delta")
            if not isinstance(delta, dict):
                raise ValueError("invalid_delta")
            if delta.get("tool_calls") or delta.get("function_call"):
                raise ValueError("unexpected_native_tool")
            content = delta.get("content")
            if content is not None:
                if not isinstance(content, str):
                    raise ValueError("invalid_content")
                text.append(content)
    result = meter.finish(clock(), stream_complete=complete)
    answer = "".join(text)
    result["empty"] = not answer.strip()
    result["usable"] = result["stream_complete"] and result["finish_reason"] == "stop" and not result["empty"]
    return answer if result["usable"] else "", result


def local_completion(port, model, messages, *, key, tokens, seconds, llama_b13718=False):
    """仅限独占窗口创建的回环进程。HTTPConnection 不使用环境代理或跳转。"""
    import http.client
    import json
    import time
    if (type(port) is not int or not 1024 <= port <= 65535 or port == 38117
            or not key or type(tokens) is not int or not 1 <= tokens <= 3072
            or not 0 < seconds <= 90):
        raise ValueError("invalid_window_config")
    body = json.dumps(dict(model=model, messages=messages, stream=True,
                           stream_options={"include_usage": True}, max_tokens=tokens,
                           temperature=0), ensure_ascii=False).encode()
    start = time.monotonic()
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=seconds)
    try:
        client.request("POST", "/v1/chat/completions", body,
                       {"Content-Type":"application/json", "Authorization":"Bearer "+key})
        with client.getresponse() as response:
            if response.status != 200 or response.headers.get_content_type() != "text/event-stream":
                raise ValueError("invalid_backend_response")
            return read_completion(response, start, start+seconds, clock=time.monotonic,
                                   llama_b13718=llama_b13718)
    finally:
        client.close()
