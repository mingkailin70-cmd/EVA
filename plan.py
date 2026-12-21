"""只做时间段计算，不读写数据库。"""

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

MAX_ITEMS = 1000
MAX_DAYS = 30


@dataclass(frozen=True, order=True)
class Span:
    start: datetime
    end: datetime

    def meets(self, other):
        return self.start < other.end and other.start < self.end


@dataclass(frozen=True)
class Task:
    id: str
    minutes: int
    priority: int = 0
    due: datetime | None = None
    planned: Span | None = None
    done: bool = False


def _aware(dt, offset):
    if not isinstance(dt, datetime) or dt.utcoffset() is None or dt.utcoffset() != offset:
        raise ValueError("timestamps_require_same_explicit_offset")
    return dt


def _merge(spans):
    out = []
    for s in sorted(spans):
        if out and s.start <= out[-1].end:
            out[-1] = Span(out[-1].start, max(out[-1].end, s.end))
        else:
            out.append(s)
    return out


def _quiet_spans(now, until, quiet):
    if not quiet:
        return []
    a, b = quiet
    day = now.date() - timedelta(days=1)
    out = []
    while day <= until.date():
        start = datetime.combine(day, a, now.tzinfo)
        end = datetime.combine(day + timedelta(days=b < a), b, now.tzinfo)
        if start < until and end > now:
            out.append(Span(start, end))
        day += timedelta(days=1)
    return out


def _gaps(windows, busy, cap):
    for w in windows:
        t = w.start
        end = min(w.end, cap)
        for block in busy:
            if block.end <= t:
                continue
            if block.start >= end:
                break
            if t < block.start:
                yield Span(t, block.start)
            t = max(t, block.end)
        if t < end:
            yield Span(t, end)


def _fit(windows, busy, duration, cap):
    return next(
        (
            Span(x.start, x.start + duration)
            for x in _gaps(windows, busy, cap)
            if x.end - x.start >= duration
        ),
        None,
    )


def first_free(window, busy, duration):
    """在指定窗口内找第一段连续空闲时间，相邻的两个时段不算冲突。"""
    return _fit([window], _merge(busy), duration, window.end)


def _as_span(s):
    return None if s is None else {"start": s.start.isoformat(), "end": s.end.isoformat()}


def propose(*, now, until, tasks, availability, busy, quiet=None):
    """Return deltas and post-plan advisories; never mutate inputs or apply proposals."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("timestamps_require_same_explicit_offset")
    offset = now.utcoffset()
    _aware(until, offset)
    if not now < until <= now + timedelta(days=MAX_DAYS):
        raise ValueError("invalid_horizon")
    if len(tasks) > MAX_ITEMS or len(busy) > MAX_ITEMS or len(availability) > MAX_ITEMS:
        raise ValueError("input_limit")
    if quiet is not None and (
        not isinstance(quiet, (tuple, list))
        or len(quiet) != 2
        or any(not isinstance(x, time) or x.tzinfo is not None for x in quiet)
        or quiet[0] == quiet[1]
    ):
        raise ValueError("invalid_quiet_hours")

    def validate_span(s):
        if not isinstance(s, Span) or _aware(s.start, offset) >= _aware(s.end, offset):
            raise ValueError("invalid_span")
        return s

    ids = set()
    for t in tasks:
        if (
            not isinstance(t, Task)
            or not isinstance(t.id, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", t.id)
            or t.id in ids
        ):
            raise ValueError("invalid_or_duplicate_task_id")
        ids.add(t.id)
        if (
            type(t.minutes) is not int
            or not 1 <= t.minutes <= 1440
            or type(t.priority) is not int
            or not 0 <= t.priority <= 9
            or type(t.done) is not bool
        ):
            raise ValueError("invalid_task")
        if t.due is not None:
            _aware(t.due, offset)
        if t.planned is not None:
            validate_span(t.planned)
    raw_windows = [validate_span(s) for s in availability]
    windows = _merge(
        [
            Span(max(now, s.start), min(until, s.end))
            for s in raw_windows
            if max(now, s.start) < min(until, s.end)
        ]
    )
    quiet_blocks = _quiet_spans(now, until, quiet)
    quiet_now = any(s.start <= now < s.end for s in quiet_blocks)
    # 先锁定已完成和正在进行的时段，避免优先级顺序改变占用判断。
    fixed = [t.planned for t in tasks if t.planned and (t.done or t.planned.start < now < t.planned.end)]
    occupied = _merge([validate_span(s) for s in busy] + quiet_blocks + fixed)
    ordered = sorted((t for t in tasks if not t.done), key=lambda t: (-t.priority, t.due or until, t.id))
    placed = set()
    reasons = {}
    advisory = []
    changes = []

    # Valid existing appointments are fixed first; re-plan only conflicts, expired slots and unscheduled tasks.
    for t in ordered:
        if t.planned is None:
            reasons[t.id] = "not_scheduled"
            continue
        s = t.planned
        if s.end <= now:
            reasons[t.id] = "past_slot"
        elif s.start < now:
            placed.add(t.id)
        elif (
            s.end - s.start < timedelta(minutes=t.minutes)
            or not any(w.start <= s.start and s.end <= w.end for w in windows)
            or any(s.meets(b) for b in occupied)
            or (t.due is not None and s.end > t.due)
        ):
            reasons[t.id] = "registered_conflict_or_outside_window"
        else:
            occupied = _merge(occupied + [s])
            placed.add(t.id)

    for t in ordered:
        if t.due is not None and t.due < now:
            advisory.append({"task_id": t.id, "kind": "overdue", "due": t.due.isoformat()})
        if t.id in placed:
            continue
        cap = min(until, t.due) if t.due is not None and t.due >= now else until
        s = _fit(windows, occupied, timedelta(minutes=t.minutes), cap)
        if s is None:
            advisory.append(
                {
                    "task_id": t.id,
                    "kind": "no_registered_window" if not windows else "no_conflict_free_slot",
                }
            )
        else:
            occupied = _merge(occupied + [s])
            changes.append(
                {"task_id": t.id, "reason": reasons[t.id], "from": _as_span(t.planned), "to": _as_span(s)}
            )
    return {
        "status": "proposal_only",
        "basis": "registered_slots_only_not_actual_availability",
        "changes": changes,
        "advisories": advisory,
        "quiet_now": quiet_now,
        "advisory_delivery": "defer" if quiet_now else "preview_only",
        "completed_preserved": sorted(t.id for t in tasks if t.done),
    }
