import json
from datetime import datetime, time
from plan import Span, Task, propose

def d(s):
    return datetime.fromisoformat("2026-12-21T" + s + ":00+08:00")

def span(a,b):
    return Span(d(a),d(b))

if __name__ == "__main__":
    print(json.dumps(propose(now=d("09:30"),until=d("18:00"),
        tasks=[Task("review.done",30,planned=span("08:30","09:00"),done=True),
               Task("review.overdue",30,priority=7,due=d("09:00")),
               Task("review.conflict",45,priority=5,due=d("14:00"),planned=span("10:15","11:00")),
               Task("review.keep",30,planned=span("11:30","12:00"))],
        availability=[span("10:00","14:00")],busy=[span("10:00","10:45")],
        quiet=(time(22),time(8))),ensure_ascii=False,indent=2))
