"""只在宿主已经加载的本地模型上选择策略，绝不由提示词启动或更换模型。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    model: str
    effort: str
    tokens: int


def route(frame, *, resident="qwen"):
    if resident not in ("qwen", "muse"):
        raise ValueError("未知本地模型")
    progress = frame.get("reviewProgress", {})
    retry = bool(progress.get("failed") or progress.get("correction") or frame.get("correctJson"))
    choices = frame.get("available", progress.get("remaining", ()))
    # 多域首次决策或纠错使用低档思考，其余步骤快速返回。
    complex_step = retry or (len(choices) > 1 and not (
        frame.get("completed") or progress.get("completed") or progress.get("canFinish")))
    if resident == "muse":
        return Route("muse", "low" if complex_step else "off", 256 if complex_step else 96)
    return Route("qwen", "low" if complex_step else "off", 384 if complex_step else 192)


def choose(frame, infer):
    """只有一条可走路径时跳过推理。模型无权增补工具参数。"""
    ready = frame["available"]
    if len(ready) == 1:
        return ready[0], "dependency"
    try:
        reply = infer(frame)
    except TokenLimit:
        return ready[0], "budget"
    if isinstance(reply, str):
        name = reply.strip().strip('"')
        if name in ready:
            return name, "model"
    return ready[0], "fallback"


class TokenLimit(ValueError):
    """本次推理已排干，未取得完整答案。"""


class StepRouter:
    """宿主登记本机推理端口。一次只允许一个就绪模型，不从请求读取地址或模型名。"""

    def __init__(self, qwen, *, muse=None):
        self.qwen = qwen
        self.muse = muse

    def __call__(self, prompt, raw):
        import json
        from eva_queue import Busy
        frame = json.loads(raw)
        if (set(frame) != {"available", "completed"} or
                any(type(names) is not list or any(type(n) is not str for n in names)
                    for names in frame.values())):
            raise ValueError("invalid tool frame")
        # 切换期间不提交推理。失败后不向另一个模型重发。
        ports = [(name, port) for name, port in (("qwen", self.qwen), ("muse", self.muse))
                 if port is not None and port.ready()]
        if len(ports) != 1:
            raise Busy("planner_unavailable")
        name, port = ports[0]
        policy = route(frame, resident=name)
        return port.complete_step(policy, prompt, raw)
