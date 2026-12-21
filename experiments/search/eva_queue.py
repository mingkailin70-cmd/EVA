"""EVA：单模型、有限 FIFO、会话内取消。只在进程内保存活动令牌。"""
from collections import deque
from dataclasses import dataclass, field
import re
import secrets
import threading
import time


class Busy(Exception):
    pass


@dataclass(eq=False)
class _Job:
    session: str = field(repr=False)
    token: str = field(default_factory=lambda: secrets.token_hex(24), repr=False)
    stop: threading.Event = field(default_factory=threading.Event)
    phase: str = "waiting"


class GenerationQueue:
    def __init__(self, max_waiters=3, timeout=180):
        if type(max_waiters) is not int or max_waiters < 0 or not 0 < timeout <= 3600:
            raise ValueError("invalid queue settings")
        self.capacity = 1 + max_waiters
        self.timeout = timeout
        self.cv = threading.Condition()
        self.jobs = deque()

    def status(self):
        with self.cv:
            return {"phase": self.jobs[0].phase if self.jobs else "idle",
                    "waiting": max(0, len(self.jobs) - 1)}

    def cancel(self, session, token):
        if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{48}", token):
            return "unknown"
        with self.cv:
            for job in self.jobs:
                if job.session != session or not secrets.compare_digest(job.token, token):
                    continue
                if job.phase == "committing":
                    return "too_late"
                job.stop.set()
                if job.phase == "waiting":
                    self.jobs.remove(job)
                    self.cv.notify_all()
                    return "cancelled"
                job.phase = "stopping"
                return "stopping"
            return "unknown"

    def run(self, session, accept, produce, emit, persist, *, idle_only=False):
        """先发送令牌与排队数；产出完整答案后才允许写入一次。"""
        job = _Job(session)
        with self.cv:
            ahead = len(self.jobs)
            if idle_only and ahead:
                return "busy"
            if ahead >= self.capacity:
                return "full"
            self.jobs.append(job)
            deadline = time.monotonic() + self.timeout
        try:
            accept(job.token, ahead)
            with self.cv:
                while not job.stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise Busy("queue_timeout")
                    if self.jobs[0] is job:
                        job.phase = "running"
                        break
                    self.cv.wait(remaining)
                if job.stop.is_set():
                    return "cancelled"

            parts = []
            try:
                for part in produce(job.stop):
                    # 不提前关闭迭代器，避免杀掉预热的子进程或污染下一轮协议。
                    if job.stop.is_set() or not part:
                        continue
                    if not parts:
                        part = part.lstrip()
                        if not part:
                            continue
                    try:
                        emit(part)
                    except OSError:
                        self.cancel(session, job.token)
                    else:
                        parts.append(part)
            except (OSError, ValueError, Busy):
                if not job.stop.is_set():
                    raise
            with self.cv:
                if job.stop.is_set():
                    return "cancelled"
                if not parts:
                    raise ValueError("empty_generation")
                # 一旦进入原子提交，就不能再告诉前端“已取消”。
                job.phase = "committing"
            persist("".join(parts))
            return "done"
        finally:
            with self.cv:
                if job in self.jobs:
                    self.jobs.remove(job)
                self.cv.notify_all()


def exclusive_stream(engine, limit, demand, stop, make_stream, startup_seconds=180):
    """模型启动、恢复和释放共用原有监督锁；等待冷启动时不能拿着锁。"""
    deadline = time.monotonic() + startup_seconds
    while not stop.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Busy("model_timeout")
        if demand is not None:
            demand.touch()
        if engine.ready():
            if not limit.acquire(timeout=min(0.2, remaining)):
                continue
            try:
                if stop.is_set():
                    return
                if engine.ready():
                    output = make_stream()
                    if not stop.is_set():
                        yield from output
                    return
            finally:
                try:
                    if demand is not None:
                        demand.touch()
                finally:
                    limit.release()
        elif demand is None:
            raise Busy("model_unavailable")
        stop.wait(min(0.1, remaining))
