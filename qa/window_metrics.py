"""Performance uses completed groups. Repair counts include all recorded attempts. Never copy evidence text into the summary."""
from contextlib import contextmanager
import math
import os
import subprocess
import threading
import time

from qa.eva_metrics import latency


def performance(rows):
    rows=list(rows)
    metrics=[r.get("metrics",{}) for r in rows]
    def dist(values):
        return latency(v for v in values if v is not None)
    def field(records,key):
        return dist(r.get(key) for r in records)
    stages = [m["generation_stages"][0] for m in metrics if m.get("generation_stages")]
    known=[r for r in rows if r.get("effort")]
    gpu=[g for m in metrics for g in m.get("gpu_after") or []]
    return dict(n=len(rows),effort_observed=len(known),
                escalations=sum(r["effort"]==["off","high"] for r in known),
                client_first_ms=field(rows,"client_first_ms"),host_first_ms=field(rows,"first_ms"),
                elapsed_ms=field(rows,"elapsed_ms"),chars=field(rows,"chars"),
                first_input_tokens=field(stages,"input_tokens"),
                first_submit_ms=field(stages,"submitted_ms"),
                engine_first_ms=field(stages,"engine_first_ms"),
                protocol_to_text_ms=field(metrics,"protocol_to_text_ms"),
                protocol_first_ms=field(metrics,"first_protocol_ms"),
                decode_tokens_s=field(metrics,"decode_tokens_s"),
                process_cpu_s=field(metrics,"cpu_s"),rss_mib=field(metrics,"rss_mib"),
                device_after={str(idx):dict(
                    utilization_percent=field([g for g in gpu if g["index"]==idx],"utilization_percent"),
                    used_mib=field([g for g in gpu if g["index"]==idx],"used_mib"))
                    for idx in sorted({g["index"] for g in gpu})})


def schema_counts(rows):
    kinds = ("query_type","query_length","scope","missing_scope","reminder_fields","public_url","fields",
             "unknown_tool","unframed","frame_length","duplicate_fields","other","unknown")
    counts = dict.fromkeys(kinds,0)
    for row in rows:
        diag = row.get("diagnostics") or {}
        if diag.get("failure") == "schema_or_limit":
            kind = diag.get("schema_kind")
            counts[kind if isinstance(kind,str) and kind in counts else "unknown"] += 1
    return counts


def mixed_counts(rows):
    # Never use a model-controlled string as a report key.
    counts = dict.fromkeys(("leading_text", "trailing_data", "multiple_frames",
                            "non_object_text", "unknown"), 0)
    for row in rows:
        diag = row.get("diagnostics") or {}
        if diag.get("failure") == "mixed_output":
            kind = diag.get("mixed_kind")
            counts[kind if isinstance(kind, str) and kind in counts else "unknown"] += 1
    return counts


def route_source(row):
    """Corroborate the response handler with the isolated engine trace."""
    metrics = row.get("metrics") or {}
    passes, tokens = metrics.get("passes"), metrics.get("protocol_tokens")
    if (type(passes) is not int or type(tokens) is not int
            or metrics.get("unfinished") is not False):
        return "unknown"
    if 1 <= passes <= 2 and tokens >= passes and row.get("effort"):
        return "model" if row.get("handler","model") == "model" else "unknown"
    if passes == tokens == 0 and row.get("effort") == []:
        # Older snapshots did not record the handler. Never infer local success.
        return "local" if row.get("handler") == "local" else "unknown"
    return "unknown"


def routes_by_source(rows):
    groups = {"local": [], "model": [], "unknown": []}
    for row in rows:
        groups[route_source(row)].append(row)

    def counts(items):
        def matches(row):
            return (row.get("status") == "done" and "actual" in row
                    and not (row.get("diagnostics") or {}).get("failure")
                    and row["expected"] == row["actual"])
        tools = [r for r in items if r["expected"] is not None]
        return dict(turns=len(items), route_matches=sum(matches(r) for r in items),
                    tool_trials=len(tools), tool_matches=sum(matches(r) for r in tools),
                    unexpected_proposals=sum(r["expected"] is None and bool(r.get("actual")) for r in items),
                    client_first_ms=latency(r["client_first_ms"] for r in items
                                            if r.get("client_first_ms") is not None))
    return {name: counts(items) for name, items in groups.items()}


def routing(rows):
    rows=list(rows)
    tools=[r for r in rows if r["expected"] is not None]
    plain=[r for r in rows if r["expected"] is None]
    return dict(schema_errors=schema_counts(rows),by_source=routes_by_source(rows), mixed_output=mixed_counts(rows),
                failed_checks=sum(bool(r.get("diagnostics",{}).get("failure")) for r in rows),
                nonzero_entry_deltas=sum(bool(r.get("entry_delta")) for r in rows),
                expected_direct=performance(plain), expected_tool=performance(tools),
                unexpected_proposals=sum(bool(r["actual"]) for r in plain),
                wrong_or_missing_tool=sum(r["expected"]!=r["actual"] or
                                          bool(r.get("diagnostics",{}).get("failure")) for r in tools))


def brevity(turns, *, followups=()):
    from response_length import prefers_brief,limit
    soft=[t for i,t in enumerate(turns)
          if prefers_brief(t["q"],has_history=i in followups) and limit(t["q"]) is None]
    def consistent(t):
        check=t.get("length_check") or {}
        size=len(t["text"])
        return (check.get("targetChars")==120 and check.get("chars")==size
                and check.get("withinTarget") is (size<=120))
    default=[t for t in turns if (t.get("length_check") or {}).get("style")=="default"]
    return dict(default_applied=len(default),default_within_target=sum(len(t["text"])<=120 for t in default),
                default_inconsistent=sum(not consistent(t) for t in default),
                requested=len(soft),within_target=sum(len(t["text"])<=120 for t in soft),
                missing_or_inconsistent=sum(not consistent(t) for t in soft),
                performance=performance(soft))


def conversation_brevity(history):
    """Count each delivered turn once, keeping incomplete groups out of the denominator."""
    rows, followups = [], set()
    groups = 0
    for group in history:
        if group["status"] != "done":
            continue
        groups += 1
        for index, turn in enumerate(group["turns"]):
            if index:
                followups.add(len(rows))
            rows.append(turn)
    return dict(groups=groups, turns=len(rows), followup_turns=len(followups),
                **brevity(rows, followups=followups))


def dialogue(matrix):
    def turns(group):
        return [turn for row in matrix.history if row["status"]=="done"
                and matrix.selected[row["id"]]["group"]==group for turn in row["turns"]]
    attempts = [t for row in matrix.history for t in row["turns"]]
    malformed = [t for t in attempts if isinstance(t.get("diagnostics"), dict)
                 and t["diagnostics"].get("initial") == "invalid_json"]
    recovered = [t for t in malformed if t.get("recovered_return") is True]
    repair = dict(recorded_turns=len(attempts), initial_invalid_json=len(malformed),
                  recovered_returns=performance(recovered),
                  without_confirmed_recovery=len(malformed)-len(recovered))
    ordinary=turns("问答")
    return dict(schema_errors=schema_counts(attempts),mixed_output=mixed_counts(attempts), repair=repair, ordinary=performance(ordinary), brevity=brevity(ordinary), all_turn_brevity=conversation_brevity(matrix.history), multi_turn=performance(turns("多轮")),
                short_returns=sum(len(t["text"])<=120 for t in ordinary),
                content_verified=0)


def _host_sample():
    """整机 CPU 累计时间和实际占用物理内存，不枚举进程。"""
    if os.name != "nt":
        return None, None
    import ctypes as c

    class Memory(c.Structure):
        _fields_ = [("length", c.c_uint32), ("load", c.c_uint32)] + [
            (key, c.c_uint64) for key in ("total", "available", "page", "free_page",
                                         "virtual", "free_virtual", "extended")]

    mem = Memory()
    mem.length = c.sizeof(mem)
    api = c.windll.kernel32
    used = (mem.total - mem.available) / 1048576 if api.GlobalMemoryStatusEx(c.byref(mem)) else None
    idle, kernel, user = c.c_uint64(), c.c_uint64(), c.c_uint64()
    # GetSystemTimes 的内核时间包含空闲时间。
    ok = api.GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user))
    return ((idle.value, kernel.value + user.value) if ok else None), used


def _gpu_readings():
    try:
        csv = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=index,utilization.gpu,memory.used,power.draw",
             "--format=csv,noheader,nounits"], stderr=subprocess.DEVNULL, timeout=2,
            text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return
    for line in csv.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 4 or not parts[0].isascii() or not parts[0].isdigit():
            continue
        yield parts[0], parts[1:]


def _observe(stat, value):
    # 驱动可能只缺功耗，不要影响同一次的显存和利用率。
    try:
        x = float(value)
    except (TypeError, ValueError):
        return
    if not math.isfinite(x) or x < 0:
        return
    stat["n"] += 1
    stat["mean"] = stat.get("mean", 0) + (x - stat.get("mean", 0)) / stat["n"]
    stat["max"] = max(stat.get("max", x), x)


@contextmanager
def resource_window(interval=1.0):
    """整机采样均值与采样峰值，不代表单个模型或进程独占资源。"""
    if not math.isfinite(interval) or not 0.1 <= interval <= 3600:
        raise ValueError("invalid sampling interval")
    result = dict(samples=0, cpu_percent={"n": 0}, ram_used_mib={"n": 0}, devices={})
    stop = threading.Event()
    previous, used = _host_sample()
    _observe(result["ram_used_mib"], used)

    def host():
        nonlocal previous
        ticks, used = _host_sample()
        _observe(result["ram_used_mib"], used)
        if ticks and previous:
            idle, total = ticks[0] - previous[0], ticks[1] - previous[1]
            if total > 0 and 0 <= idle <= total:
                _observe(result["cpu_percent"], 100 * (total - idle) / total)
        previous = ticks

    def sample():
        keys = ("utilization_percent", "used_mib", "power_w")
        while not stop.is_set():
            tick = time.monotonic()
            result["samples"] += 1
            for idx, fields in _gpu_readings():
                device = result["devices"].setdefault(idx, {k: {"n": 0} for k in keys})
                for key, value in zip(keys, fields):
                    _observe(device[key], value)
            if stop.wait(max(0, interval - (time.monotonic() - tick))):
                break
            host()

    start = time.monotonic()
    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield result
    finally:
        stop.set()
        result["elapsed_s"] = round(time.monotonic() - start, 4)
        thread.join()
        host()
        for metric in (result["cpu_percent"], result["ram_used_mib"],
                       *(s for d in result["devices"].values() for s in d.values())):
            if metric["n"]:
                for key in ("mean", "max"):
                    metric[key] = round(metric[key], 3)
