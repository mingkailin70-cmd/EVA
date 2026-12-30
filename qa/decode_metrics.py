"""Single-flight QA telemetry. Only timestamps and counts, never token contents."""
from contextlib import contextmanager
import json
import subprocess
import time


def completed_stream(events):
    return bool(events and events[-1].get("done") is True and
                not any(event.get(key) for event in events
                        for key in ("error","discard","cancelled","canceled")))


def continuation(events):
    """Only a completed response can supply one ephemeral next-turn token."""
    if not completed_stream(events):
        return None, None
    end = events[-1]
    proposal = end.get("toolProposal")
    clarification = end.get("clarificationToken")
    if proposal and clarification:
        return None, None
    token = proposal.get("draftToken") if proposal else clarification
    if not isinstance(token,str) or not token:
        return None, None
    return ("draft" if proposal else "clarification"), token


def displayed_text(events):
    parts=[]
    for event in events:
        if event.get("replaceText") is True:
            parts.clear()
        parts.append(event.get("text",""))
    return "".join(parts)


def read_events(response, start, clock=time.monotonic, *, deadline=None, metrics=None):
    events, first = [], None
    for line in response:
        if deadline is not None and clock() >= deadline:
            raise TimeoutError("window deadline")
        event = json.loads(line)
        if first is None and event.get("text"):
            received = clock()
            first = round(1000*(received-start))
            if metrics is not None and "_received" in metrics:
                metrics["_received"] = received
        events.append(event)
    return events, first


class Decode:
    def __init__(self, start):
        self.start = start
        self.turns = []
        self.pending = None

        self.submissions = []

    def stages(self, received):
        # Never pair an interrupted or empty pass with a later generation.
        if not self.turns or self.pending or len(self.turns) != len(self.submissions):
            return {}
        previous = self.start
        stages = []
        for (count,at),(first,last,_) in zip(self.submissions,self.turns):
            if not previous <= at <= first <= last:
                return {}
            stages.append(dict(input_tokens=count,submitted_ms=round(1000*(at-self.start)),
                               engine_first_ms=round(1000*(first-at))))
            previous = last
        result = dict(generation_stages=stages)
        if received is not None and received >= self.turns[0][0]:
            result["protocol_to_text_ms"] = round(1000*(received-self.turns[0][0]))
        return result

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
    result = dict(_received=None)

    def line():
        packet = raw()
        trace.observe(packet, clock())
        return packet

    previous_hook = vars(engine).get("on_prompt_submitted")
    had_hook = "on_prompt_submitted" in vars(engine)
    engine.on_prompt_submitted = lambda count: trace.submissions.append((count,clock()))
    engine.line = line
    try:
        yield result
    finally:
        if previous is None:
            del engine.line
        else:
            engine.line = previous
        if had_hook:
            engine.on_prompt_submitted = previous_hook
        else:
            del engine.on_prompt_submitted
        result.update(trace.summary())
        result.update(trace.stages(result.pop("_received",None)))
        after = stats(engine.proc)
        if before and after:
            result.update(cpu_s=round(after["cpu_s"]-before["cpu_s"],3),
                          rss_mib=after["rss_mib"],peak_mib=after["peak_mib"])
        result["gpu_after"] = gpu()
