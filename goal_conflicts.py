"""Read-only collision check for a proposed goal reminder."""
from datetime import datetime

import life


def conflicts(db, due):
    """Use the caller's transaction so a check and subsequent save can be atomic."""
    if not isinstance(due, datetime) or due.utcoffset() is None:
        raise ValueError("提醒时间需要带时区。")
    minute = due.astimezone(life.BJ).replace(second=0, microsecond=0)
    # Older records may carry another ISO timezone offset or include seconds.
    rows = db.execute("SELECT due FROM entries WHERE kind='task' AND done=0 AND due IS NOT NULL")
    for (value,) in rows:
        existing = datetime.fromisoformat(value)
        if existing.utcoffset() is None:
            raise ValueError("已有待办缺少时区，无法核对时间。")
        if existing.astimezone(life.BJ).replace(second=0, microsecond=0) == minute:
            return True
    # Periodic inbox delivery, including quiet-hours deferral, follows EVA's scheduler.
    for rule in db.execute("SELECT * FROM life_rules"):
        if any(delivery == minute for _, delivery in life.occurrences(rule, minute)):
            return True
    return False
