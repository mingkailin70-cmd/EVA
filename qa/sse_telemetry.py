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
