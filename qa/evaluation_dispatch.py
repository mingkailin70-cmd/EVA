"""Single approved EVA QA window. No loop, no retry, no model replacement."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from qa.evaluation_queue import host, p7, inspect_queue, require, REVISION


# Read this host-only option once at the CLI boundary. The production
# preflight rejects EVA_* settings and workers must not inherit this flag.
_RESERVE_UNTIL = None


def verify_limits(limits):
    require(limits.get("limit_id")=="codex","unknown quota")
    # Explicit, cycle-scoped host instruction. Missing or expired requests
    # always retain the normal reserve. This never changes account limits.
    reset = limits.get("secondary", {}).get("resets_at")
    use_reserve = (type(reset) is int and reset > datetime.now(timezone.utc).timestamp()
                   and _RESERVE_UNTIL == str(reset))
    for field, minutes, threshold in (("primary",300,90),("secondary",10080,85)):
        entry=limits[field]
        used=entry["used_percent"]
        require(entry["window_minutes"]==minutes and type(used) in (float,int)
                and 0<=used<(100 if use_reserve else threshold),"insufficient or unreadable quota")


def quota():
    thread=os.environ.get("CODEX_THREAD_ID","")
    require(re.fullmatch(r"[0-9a-f-]{36}",thread),"missing thread")
    path,=(Path.home()/".codex/sessions").glob("*/*/*/rollout-*-"+thread+".jsonl")
    with path.open("rb") as log:
        log.seek(max(0,path.stat().st_size-4*1024*1024))
        lines=log.readlines()
    for line in reversed(lines):
        if b'"rate_limits"' not in line:
            continue
        event=json.loads(line)
        payload=event.get("payload",{})
        if payload.get("type")!="token_count":
            continue
        limits=payload.get("rate_limits") or {}
        if limits.get("limit_id")!="codex":
            continue
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(event["timestamp"])).total_seconds()
        require(0<=age<=120,"stale quota")
        return verify_limits(limits)
    raise RuntimeError("unreadable quota")


def ticket(snapshot):
    return hashlib.sha256(json.dumps(snapshot,sort_keys=True).encode()).hexdigest()


def run_once(expected):
    quota()
    state=host.TREE/"state"
    with host.exclusive(state/"evaluation-dispatch.lock"):
        snapshot=inspect_queue()
        require(expected==ticket(snapshot) and snapshot["order"],"stale or empty queue")
        job=snapshot["order"][0]
        require(job["stage"] in ("P7","P0/P1"),"unexpected stage")
        p7.hardware_idle()
        host.preflight()
        quota()
        # The model controller still owns the GPU lock, Job deadline and restoration.
        # A controller failure leaves the receipt consumed for manual investigation.
        receipt=state/("dispatch-"+expected+".json")
        def claim():
            quota()
            with receipt.open("x",encoding="utf8") as f:
                json.dump(dict(stage=job["stage"],started=datetime.now(timezone.utc).isoformat()),f)
        if job["stage"]=="P7":
            claim()
        elif receipt.exists():
            raise FileExistsError("dispatch already claimed")
        try:
            if job["stage"]=="P7":
                require(job["model"]=="qwen","wrong model")
                p7.launch("screen-qwen")
            else:
                require(job["revision"]==REVISION,"wrong revision")
                with host.exclusive(state/"qa-model-window.lock"):
                    p7.hardware_idle()
                    host.development(REVISION, admit=claim)
        finally:
            h=host.health()
            require(h["generation"]=={"phase":"idle","waiting":0} and h["semantic"]=="idle",
                    "post-window status needs review")
            print("verified",host.powershell(host.CHECK))
        after=inspect_queue()
        require(ticket(after)!=expected,"no progress; inspect before retry")
        return after["order"]


if __name__=="__main__":
    _RESERVE_UNTIL = os.environ.pop("EVA_QA_USE_RESERVE_UNTIL", None)
    if len(sys.argv)==1:
        quota()
        snapshot=inspect_queue()
        print(json.dumps(dict(ticket=ticket(snapshot),order=snapshot["order"])))
    elif len(sys.argv)==3 and sys.argv[1]=="--run-once":
        print(json.dumps(run_once(sys.argv[2])))
    else:
        raise SystemExit("Inspect first, then --run-once with that exact ticket.")
