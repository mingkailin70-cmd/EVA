"""Codex integration envelope for the isolated EVA plan preview; never applies a proposal."""
from __future__ import annotations

import argparse
from datetime import datetime, time
import hashlib
import json
from pathlib import Path
import re
from typing import Literal, NotRequired, TypedDict

from plan import MAX_ITEMS, Span, Task, propose

READ_LIMIT = 256 * 1024

class Slot(TypedDict):
    start: str
    end: str

class TaskInput(TypedDict):
    id: str
    minutes: int
    priority: NotRequired[int]
    due: NotRequired[str | None]
    planned: NotRequired[Slot | None]
    done: NotRequired[bool]

class PlanInput(TypedDict):
    now: str
    until: str
    tasks: list[TaskInput]
    availability: list[Slot]
    busy: list[Slot]
    quiet: NotRequired[list[str] | None]

class ProposedItem(TypedDict):
    task_id: str
    disposition: Literal["proposed"]
    reason: str
    before: Slot | None
    after: Slot

class UnchangedItem(TypedDict):
    task_id: str
    disposition: Literal["unchanged"]
    reason: str
    before: Slot | None
    after: Slot | None

class Advisory(TypedDict):
    task_id: str
    kind: str
    due: NotRequired[str]

class Review(TypedDict):
    schema: Literal["eva.plan.preview.v1"]
    status: Literal["proposal_only", "stale_input"]
    input_revision: str
    basis: Literal["registered_slots_only_not_actual_availability"]
    proposed: list[ProposedItem]
    unchanged: list[UnchangedItem]
    advisories: list[Advisory]
    quiet_now: bool | None
    advisory_delivery: Literal["defer", "preview_only", "suppressed_stale"]

def _keys(obj, required, optional=()):
    if type(obj) is not dict or not set(required) <= obj.keys() or not obj.keys() <= set(required) | set(optional):
        raise ValueError("invalid_fields")
    return obj

def _items(value):
    if type(value) is not list or len(value) > MAX_ITEMS:
        raise ValueError("invalid_list_or_input_limit")
    return value

def _date(s):
    if type(s) is not str or len(s) > 40:
        raise ValueError("invalid_datetime")
    try:
        t = datetime.fromisoformat(s)
    except ValueError as e:
        raise ValueError("invalid_datetime") from e
    if t.utcoffset() is None:
        raise ValueError("timestamps_require_same_explicit_offset")
    return t

def _span(raw):
    x = _keys(raw, ("start", "end"))
    return Span(_date(x["start"]), _date(x["end"]))

def _encode_span(s) -> Slot | None:
    return None if s is None else {"start": s.start.isoformat(), "end": s.end.isoformat()}

def _quiet(quiet):
    if quiet is None:
        return None
    if type(quiet) is not list or len(quiet) != 2 or any(type(x) is not str or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", x, re.ASCII) for x in quiet):
        raise ValueError("invalid_quiet_hours")
    return tuple(time.fromisoformat(x) for x in quiet)

def _parse(raw):
    x = _keys(raw, ("now", "until", "tasks", "availability", "busy"), ("quiet",))
    tasks = []
    for row in _items(x["tasks"]):
        y = _keys(row, ("id", "minutes"), ("priority", "due", "planned", "done"))
        tasks.append(Task(
            id=y["id"], minutes=y["minutes"], priority=y.get("priority", 0),
            due=_date(y["due"]) if y.get("due") is not None else None,
            planned=_span(y["planned"]) if y.get("planned") is not None else None,
            done=y.get("done", False),
        ))
    return dict(now=_date(x["now"]), until=_date(x["until"]), tasks=tasks,
                availability=[_span(z) for z in _items(x["availability"])],
                busy=[_span(z) for z in _items(x["busy"])], quiet=_quiet(x.get("quiet")))

def _revision(args):
    def spans(ss):
        return [_encode_span(s) for s in sorted(set(ss))]
    payload = {
        "schema": "eva.plan.preview.v1",
        "now": args["now"].isoformat(),
        "until": args["until"].isoformat(),
        "availability": spans(args["availability"]),
        "busy": spans(args["busy"]),
        "quiet": [x.isoformat() for x in args["quiet"]] if args["quiet"] else None,
        "tasks": [{
            "id": x.id, "minutes": x.minutes, "priority": x.priority, "done": x.done,
            "due": x.due.isoformat() if x.due else None, "planned": _encode_span(x.planned),
        } for x in sorted(args["tasks"], key=lambda x: x.id)],
    }
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    # Fingerprint for equal ingress snapshots only. Not an approval or an authentication token.
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

def build_review(data: PlanInput, *, expected_input_revision: str | None = None) -> Review:
    """Preview or compare a full host-supplied snapshot; no apply/commit operation."""
    if expected_input_revision is not None and (
        type(expected_input_revision) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_input_revision)
    ):
        raise ValueError("invalid_expected_revision")
    args = _parse(data)
    preview = propose(**args)  # Validates settings, limits, conflicts and task IDs.
    rev = _revision(args)
    if expected_input_revision is not None and rev != expected_input_revision:
        return dict(schema="eva.plan.preview.v1", status="stale_input", input_revision=rev,
                    basis=preview["basis"], proposed=[], unchanged=[], advisories=[],
                    quiet_now=None, advisory_delivery="suppressed_stale")
    proposed = [{
        "task_id": row["task_id"], "disposition": "proposed", "reason": row["reason"],
        "before": row["from"], "after": row["to"],
    } for row in preview["changes"]]
    moved = {r["task_id"] for r in proposed}
    problems = {r["task_id"]:r["kind"] for r in preview["advisories"] if r["kind"].startswith("no_")}
    unchanged = []
    for task in sorted(args["tasks"], key=lambda x: x.id):
        if task.id in moved:
            continue
        if task.done:
            reason = "completed_protected"
        elif task.id in problems:
            reason = problems[task.id]
        elif task.planned and task.planned.start < args["now"] < task.planned.end:
            reason = "in_progress_protected"
        else:
            reason = "keep_existing"
        visible = _encode_span(task.planned)
        unchanged.append({"task_id":task.id,"disposition":"unchanged","reason":reason,"before":visible,"after":visible})
    return dict(schema="eva.plan.preview.v1",status="proposal_only",input_revision=rev,basis=preview["basis"],
                proposed=proposed,unchanged=unchanged,advisories=preview["advisories"],
                quiet_now=preview["quiet_now"],advisory_delivery=preview["advisory_delivery"])

def demo_input() -> PlanInput:
    def s(day,a,b):
        return {"start":f"2026-12-{day:02d}T{a}:00+08:00","end":f"2026-12-{day:02d}T{b}:00+08:00"}
    return {
        "now":"2026-12-21T09:30:00+08:00","until":"2026-12-28T21:00:00+08:00",
        "availability":[s(22,"19:00","20:00"),s(24,"18:00","18:45"),s(27,"14:00","14:45")],
        "busy":[s(22,"19:00","19:15")],"quiet":["22:00","08:00"],
        "tasks":[
            {"id":"review.done","minutes":30,"done":True,"planned":s(20,"13:00","13:30")},
            {"id":"review.one","minutes":45,"priority":9,"due":"2026-12-22T21:00:00+08:00","planned":s(22,"19:00","19:45")},
            {"id":"review.two","minutes":45,"priority":7,"due":"2026-12-24T21:00:00+08:00"},
            {"id":"review.three","minutes":45,"priority":6,"due":"2026-12-27T16:00:00+08:00"},
            {"id":"review.optional","minutes":60},
        ],
    }

def _unique_pairs(pairs):
    result = {}
    for k,v in pairs:
        if k in result:
            raise ValueError("duplicate_json_key")
        result[k]=v
    return result

def main():
    p=argparse.ArgumentParser(description="Read-only Codex plan-review envelope (no apply operation)")
    src=p.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo",action="store_true",help="Use built-in synthetic study task")
    src.add_argument("--input",type=Path,help="Read explicitly selected UTF-8 JSON snapshot")
    p.add_argument("--expected-revision",help="Show stale_input if this fingerprint no longer matches")
    a=p.parse_args()
    try:
        if a.demo:
            x=demo_input()
        else:
            with a.input.open("rb") as stream:
                raw=stream.read(READ_LIMIT+1)
            if len(raw)>READ_LIMIT:
                raise ValueError("snapshot_too_large")
            x=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_unique_pairs)
        print(json.dumps(build_review(x,expected_input_revision=a.expected_revision),indent=2,ensure_ascii=False))
    except (ValueError,OSError,RecursionError) as exc:
        # Do not echo the submitted file contents or host paths on error.
        p.exit(2,json.dumps({"status":"invalid_input","reason":type(exc).__name__})+"\n")

if __name__=="__main__":
    main()
