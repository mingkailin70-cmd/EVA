"""Offline, text-free telemetry for each frozen P7 configuration, never a quality score."""
from collections import Counter
import hashlib
import json
import math
import re

from qa.p7_dialog import scope
from qa.p7_window import LAB, DIGEST, frozen


def distribution(values):
    xs = sorted(v for v in values if v is not None)
    if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in xs):
        raise ValueError("invalid timing")
    return dict(n=len(xs), **{f"p{p}":xs[math.ceil(p*len(xs)/100)-1] if xs else None
                             for p in (50,95)})


def audit(groups, rows, model):
    cursor = iter(rows)
    seen = Counter()
    lanes = {}
    timings = []
    for group in groups:
        fields = scope(group)
        lane = lanes.setdefault(fields["mode"], Counter())
        lane["planned_groups"] += 1
        lane["planned_turns"] += len(group["turns"])
        for turn in range(len(group["turns"])):
            row = next(cursor, None)
            if row is None:
                break
            expected = dict(id=group["id"],turn=turn,model=model,tokens=512,matrix=DIGEST,**fields)
            if any(type(row[k]) is not type(v) or row[k]!=v for k,v in expected.items()):
                raise ValueError("wrong sequence or configuration")
            window = row["window"]
            if not re.fullmatch(r"pilot-[0-9a-f]{16}",window):
                raise ValueError("invalid window")
            seen[window] += 1
            m = row["metrics"]
            ok = m["usable"]
            if type(ok) is not bool or (ok and (m.get("timeout") or m.get("stream_complete") is not True
                    or m.get("finish_reason")!="stop" or not row["reply"].strip())):
                raise ValueError("invalid usable response")
            lane["attempts"] += 1
            if turn==0:
                lane["started_groups"] += 1
            timings.append(m)
            if not ok:
                reason = ("timeout" if m.get("timeout") else "length" if m.get("finish_reason")=="length"
                          else "empty" if m.get("empty") else "other_failure")
                lane[reason] += 1
                break
            lane["usable_turns"] += 1
        else:
            lane["all_turns_usable_groups"] += 1
    if next(cursor,None) is not None:
        raise ValueError("extra rows")
    measured = {k:distribution(m.get(k) for m in timings) for k in ("first_visible_ms","elapsed_ms")}
    # Tokenizers differ. This is request-level throughput, not decoder speed.
    measured["completion_tokens_per_wall_s"] = distribution(
        1000*m["completion_tokens"]/m["elapsed_ms"] for m in timings
        if type(m.get("completion_tokens")) is int and m.get("elapsed_ms",0)>0)
    for lane in lanes.values():
        lane["unattempted_turns"] = lane["planned_turns"] - lane["attempts"]
    return dict(lanes=lanes, measured=measured), seen


def summarize(path, groups):
    model, config = path.stem.split("-512-")
    if not re.fullmatch("[0-9a-f]{64}",config):
        raise ValueError("invalid configuration")
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        raise ValueError("empty or incomplete ledger")
    report, windows = audit(groups,[json.loads(line) for line in raw.splitlines()],model)
    resources = []
    for window, n in windows.items():
        meta = json.loads((path.parent/window/"summary.json").read_bytes())
        if (meta["model"]!=model or meta["decode"]["ledger"]!=path.name
                or meta["decode"]["attempted"]!=n):
            raise ValueError("window summary mismatch")
        r=meta["resources"]
        gpu=r["devices"]["0"]
        resources.append(dict(window=window,attempts=n,setup_s=meta["setup_seconds"],
            peak_ram_mib=r["ram_used_mib"]["max"],peak_cpu_pct=r["cpu_percent"]["max"],
            peak_gpu_pct=gpu["utilization_percent"]["max"],peak_vram_mib=gpu["used_mib"]["max"],
            peak_power_w=gpu["power_w"]["max"]))
    return dict(model=model,configuration=config,sha256=hashlib.sha256(raw).hexdigest(),
                windows=resources,**report)


if __name__=="__main__":
    groups=frozen()
    reports=[summarize(p,groups) for p in sorted((LAB/"results").glob("*-512-*.jsonl"))]
    print(json.dumps(dict(matrix=DIGEST,semantic_scoring=False,percentile="nearest_rank",
                          configurations=reports),indent=2))
