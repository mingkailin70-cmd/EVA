"""无状态推理边界：只消费调用者明确传入的上下文，既不读库也不保存。"""
from dataclasses import dataclass
from eva_queue import Busy, exclusive_stream


@dataclass(frozen=True)
class ModelInput:
    effort: str
    profile: str
    history: tuple[tuple[str, str], ...]
    user: str
    max_tokens: int = 3072
    answer_style: str | None = None

    def __post_init__(self):
        if self.answer_style not in (None, "default", "requested"):
            raise ValueError("invalid answer style")
        if type(self.max_tokens) is not int or not 1 <= self.max_tokens <= 3072:
            raise ValueError("invalid token budget")
        if self.effort not in ("off", "low", "high"):
            raise ValueError("invalid effort")
        if not isinstance(self.profile, str) or not isinstance(self.user, str):
            raise ValueError("invalid model text")
        if type(self.history) is not tuple or len(self.history) > 48:
            raise ValueError("invalid transcript")
        for turn in self.history:
            if (type(turn) is not tuple or len(turn) != 2 or
                    turn[0] not in ("user", "assistant") or type(turn[1]) is not str):
                raise ValueError("invalid turn")

    @classmethod
    def prepare(cls, effort, profile, rows, user, *, answer_style=None):
        return cls(effort, profile, tuple((m["role"], m["content"]) for m in rows), user, answer_style=answer_style)


class ModelPort:
    def __init__(self, engine, limit, demand):
        self.engine, self.limit, self.demand = engine, limit, demand

    def can_accept(self):
        return self.demand is not None or self.engine.ready()

    def stream(self, stop, load_input, *, image=None):
        # 到队首且取得同一个引擎锁后才构造输入，不遗漏前一轮答案。
        def invoke():
            request = load_input()
            if not isinstance(request, ModelInput):
                raise ValueError("invalid model input")
            history = [{"role": role, "content": text} for role, text in request.history]
            opts = {} if request.max_tokens == 3072 else {"max_tokens": request.max_tokens}
            if request.answer_style and getattr(self.engine,"supports_answer_style",False) is True:
                opts["answer_style"]=request.answer_style
            return self.engine.stream(request.effort, request.profile, history, request.user, image=image, **opts)

        return exclusive_stream(self.engine, self.limit, self.demand, stop, invoke)

    def complete_idle(self, queue, request):
        # 提取不抢占聊天；队列的空闲检查和入队在同一把锁内。
        chunks = []
        result = queue.run("_memory", lambda *_: None,
                           lambda stop: self.stream(stop, lambda: request),
                           lambda _: None, chunks.append, idle_only=True)
        if result != "done":
            raise Busy("model_busy")
        return chunks[0]
