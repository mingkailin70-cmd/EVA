import threading
import time
import unittest
from supervisor import watch


class FakeEngine:
    def __init__(self):
        self.starts = 0
        self.online = False

    def ready(self):
        return self.online

    def start(self):
        self.starts += 1
        if self.starts == 1:
            raise OSError("simulated startup failure")
        self.online = True


class Recovery(unittest.TestCase):
    def test_retries_and_respects_shared_slot(self):
        stop = threading.Event()
        slot = threading.BoundedSemaphore(1)
        fake = FakeEngine()
        slot.acquire()
        t = threading.Thread(target=watch, args=(fake, slot, stop, (.01,)))
        # 首次启动故意失败，断言已记录异常，避免误报为真实故障。
        with self.assertLogs(level="ERROR"):
            t.start()
            try:
                time.sleep(.04)
                self.assertEqual(fake.starts, 0)
                slot.release()
                until = time.monotonic() + 1
                while not fake.ready() and time.monotonic() < until:
                    time.sleep(.01)
                self.assertTrue(fake.ready())
                self.assertEqual(fake.starts, 2)
            finally:
                stop.set()
                t.join(3)
        self.assertFalse(t.is_alive())
