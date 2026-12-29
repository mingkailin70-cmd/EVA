"""Single-flight QA telemetry. Only timestamps and counts, never token contents."""
from contextlib import contextmanager
import json
import subprocess
import time


def displayed_text(events):
    parts=[]
    for event in events:
        if event.get("replaceText") is True:
            parts.clear()
        parts.append(event.get("text",""))
    return "".join(parts)


def read_events(response, start, clock=time.monotonic, *, deadline=None):
    events, first = [], None
    for line in response:
        if deadline is not None and clock() >= deadline:
            raise TimeoutError("window deadline")
        event = json.loads(line)
        if first is None and event.get("text"):
            first = round(1000*(clock()-start))
        events.append(event)
    return events, first


class Decode:
    def __init__(self, start):
        self.start = start
        self.turns = []
        self.pending = None

    def observe(self, line, now):
        if line.startswith(b"T "):
            if self.pending is None:
                self.pending = [now, now, 1]
            else:
                self.pending[1] = now
                self.pending[2] += 1
        elif line.startswith(b"DONE") and self.pending is not None:
            self.turns.append(self.pending)
            self.pending = None

    def summary(self):
        # Multiple passes (e.g. repair) have separate prefill intervals.
        duration = sum(last-first for first,last,_ in self.turns)
        count = sum(n for _,_,n in self.turns)
        return dict(passes=len(self.turns), unfinished=self.pending is not None,
                    protocol_tokens=count,
                    first_protocol_ms=round(1000*(self.turns[0][0]-self.start)) if self.turns else None,
                    decode_tokens_s=round((count-len(self.turns))/duration,2) if duration>0 else None)


def gpu_sample():
    try:
        value = subprocess.check_output(["nvidia-smi","--query-gpu=index,utilization.gpu,memory.used",
            "--format=csv,noheader,nounits"],timeout=2,text=True,stderr=subprocess.DEVNULL)
        return [dict(index=i, utilization_percent=u, used_mib=m)
                for i,u,m in (map(int,row.split(",")) for row in value.splitlines())]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@contextmanager
def measure(engine, stats, gpu=gpu_sample, clock=time.monotonic):
    raw = engine.line
    previous = vars(engine).get("line")
    before = stats(engine.proc)
    trace = Decode(clock())
    result = {}

    def line():
        packet = raw()
        trace.observe(packet, clock())
        return packet

    engine.line = line
    try:
        yield result
    finally:
        if previous is None:
            del engine.line
        else:
            engine.line = previous
        result.update(trace.summary())
        after = stats(engine.proc)
        if before and after:
            result.update(cpu_s=round(after["cpu_s"]-before["cpu_s"],3),
                          rss_mib=after["rss_mib"],peak_mib=after["peak_mib"])
        result["gpu_after"] = gpu()
