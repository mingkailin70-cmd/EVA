"""单模型后台恢复；待办和提醒不等待模型。"""
import logging
import time
import threading


class Demand:
    """在按需模式下，只在本机有模型问答时保留模型。"""
    def __init__(self, idle_seconds=600):
        self.idle_seconds = idle_seconds
        self._last = None
        self._lock = threading.Lock()

    def touch(self):
        with self._lock:
            self._last = time.monotonic()

    def wanted(self):
        with self._lock:
            return self._last is not None and time.monotonic() - self._last < self.idle_seconds


def watch(engine, slot, stop, delay=(5, 15, 30, 60), demand=None):
    failures = 0
    restarted_at = None
    while not stop.is_set():
        if demand is not None and not demand.wanted():
            if engine.ready() and slot.acquire(blocking=False):
                try:
                    if not demand.wanted():
                        engine.close()
                        failures = 0
                finally:
                    slot.release()
            stop.wait(.5)
            continue
        if engine.ready():
            if restarted_at is not None and time.monotonic() - restarted_at >= 60:
                failures = 0
            stop.wait(2)
            continue
        if failures and stop.wait(delay[min(failures - 1, len(delay) - 1)]):
            break
        if not slot.acquire(timeout=1):
            continue
        try:
            if stop.is_set():
                return
            if demand is not None and not demand.wanted():
                continue
            engine.start()
            if not engine.ready():
                raise RuntimeError("model did not reach ready")
            restarted_at = time.monotonic()
            failures += 1
        except Exception:
            if not stop.is_set():
                failures += 1
                logging.exception("EVA 模型启动失败；稍后重试相同模型")
        finally:
            slot.release()
