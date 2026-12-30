"""开发集只读对话。每次落盘保留完整历史，按整组对话续跑。"""
import hashlib
from contextlib import nullcontext
from qa.decode_metrics import displayed_text, read_events
import json
import os
from pathlib import Path
import time
from urllib.request import Request
from uuid import uuid4

from qa.eva_baseline import cases
from qa.eva_metrics import summarize


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class Matrix:
    def __init__(self, path):
        self.path = Path(path)
        self.manifest = list(cases())
        self.selected = {c["id"]: c for c in self.manifest if c["group"] in {"问答", "多轮"}}
        root = Path(__file__).resolve().parents[1]
        sources = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in [*root.glob("*.py"), Path(__file__), root/"qa/native_chat_batch.py", root/"qa/decode_metrics.py"]}
        self.key = digest([self.manifest, sources])
        self.history = []
        self.done = {}
        self.failed = set()
        self.interrupted = set()
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf8"))
            if data["key"] != self.key or data["checksum"] != digest(data["history"]):
                raise ValueError("版本、清单或记录已变化，请另存新批次")
            for item in data["history"]:
                self.record(item, save=False)

    def record(self, item, save=True):
        key = item["id"]
        if key in self.done or key in self.failed or key not in self.selected:
            raise ValueError("重复或未知任务")
        turns = item["turns"]
        questions = self.selected[key]["turns"]
        if [t["q"] for t in turns] != questions[:len(turns)]:
            raise ValueError("轮次不匹配")
        status = item["status"]
        if status == "done":
            if len(turns) != len(questions) or not all(t["done"] for t in turns):
                raise ValueError("未完成")
            self.done[key] = dict(id=key, status=status, first_ms=turns[0]["first_ms"],
                                  elapsed_ms=sum(t["elapsed_ms"] for t in turns))
        elif status != "error":
            raise ValueError("未知状态")
        elif item.get("retryable") is True and key not in self.interrupted:
            self.interrupted.add(key)
        else:
            self.failed.add(key)
        self.history.append(item)
        if save:
            tmp = self.path.with_name(self.path.name+"."+uuid4().hex+".tmp")
            with tmp.open("x", encoding="utf8") as f:
                json.dump(dict(key=self.key, history=self.history, checksum=digest(self.history)),
                          f, ensure_ascii=False, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)

    @property
    def remaining(self):
        return len(self.selected)-len(self.done)-len(self.failed)

    def summary(self):
        rows = {r["id"]: dict(id=r["id"], status="error") for r in self.history}
        rows.update(self.done)
        return dict(coverage=summarize(self.manifest, rows.values()),terminal_failures=len(self.failed),remaining=self.remaining,
                    failed_attempts=sum(r["status"]=="error" for r in self.history))

    def run(self, client, base, deadline, model, measure=None):
        attempted = {r["id"] for r in self.history}
        for key in sorted(self.selected, key=attempted.__contains__):
            case = self.selected[key]
            if key in self.done or key in self.failed or deadline-time.monotonic() < 35 + 8*(len(case["turns"])-1):
                continue
            session = "qa_"+uuid4().hex[:16]
            item = dict(id=key, model=model, status="error", turns=[])
            for question in case["turns"]:
                start = time.monotonic()
                if deadline-start < 2:
                    item["retryable"] = True
                    item["error"] = "deadline"
                    break
                req = Request(base+"/api/chat", json.dumps(dict(session=session,text=question)).encode(),
                              {"Content-Type":"application/json","Origin":base})
                try:
                    with (measure() if measure else nullcontext({})) as metrics:
                        start = time.monotonic()
                        with client.open(req, timeout=max(.1,min(35,deadline-start))) as response:
                            events, first = read_events(response,start,deadline=deadline,metrics=metrics if measure else None)
                        elapsed = round((time.monotonic()-start)*1000)
                    end = events[-1] if events else {}
                    answer = displayed_text(events)
                    diagnostics = end.get("proposalDiagnostics")
                    clean = (end.get("done") is True and bool(answer.strip())
                             and not any(e.get(k) for e in events for k in
                                         ("toolProposal", "error", "usedMemories", "discard",
                                          "cancelled", "canceled"))
                             and not any(e.get("done") or e.get("proposalDiagnostics")
                                         for e in events[:-1]))
                    # Preserve strict baseline coverage even when repair returns text.
                    ok = clean and not diagnostics
                    recovered = (clean and diagnostics == {"initial": "invalid_json"}
                                 and metrics.get("passes") == 2 and metrics.get("unfinished") is False)
                    item["turns"].append(dict(q=question, text=answer, done=ok,
                        recovered_return=recovered,
                        first_ms=end.get("firstMs"), elapsed_ms=elapsed,
                        client_first_ms=first, metrics=metrics, chars=len(answer),
                        effort=[e["reasoning"] for e in events if "reasoning" in e],
                        tool=(end.get("toolProposal") or {}).get("tool"), error=end.get("error"),
                        length_check=end.get("lengthCheck"),diagnostics=end.get("proposalDiagnostics")))
                    if not ok:
                        item["error"] = "incomplete or unexpected response"
                        break
                except (OSError, ValueError) as exc:
                    item["retryable"] = isinstance(exc,(TimeoutError,ConnectionError))
                    item["error"] = ("deadline" if isinstance(exc, TimeoutError) and time.monotonic() >= deadline
                                     else type(exc).__name__)
                    break
            else:
                item["status"] = "done"
            self.record(item)
            if item.get("error") in {"TimeoutError","deadline"}:
                break
