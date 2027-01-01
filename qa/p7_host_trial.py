"""P7 paired host trial. Only inside an isolated worker owned by the window controller."""
from datetime import datetime
from pathlib import Path
import hashlib
import json
import threading
import time
from urllib.request import build_opener, ProxyHandler, Request
from uuid import uuid4

from qa import native_chat_batch as native
from qa.chat_receipts import Fixtures
from qa.decode_metrics import continuation, displayed_text, read_events
from qa.p7_dialog import scope
from qa.p7_window import MATRIX, DIGEST, TREE, require


def proposal_diagnostics(raw):
    """Keep only known host enums. Never log control frames or user material."""
    allowed = {
        "initial": ("invalid_json",),
        "failure": ("mixed_output", "invalid_json", "schema_or_limit",
                    "missing_card", "unsupported_action"),
        "mixed_kind": ("multiple_frames", "leading_text", "trailing_data", "non_object_text"),
    }
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k, values in allowed.items() if raw.get(k) in values}


def groups():
    raw = MATRIX.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "host matrix changed")
    manifest = json.loads(raw)
    for path, digest in manifest["source_sha256"].items():
        if path == "qa/model_window.py":
            digest = "c42e67f4237b2f5f3c32978c11c77853886f447621b2c2fff998c60984f9209f"
        require(hashlib.sha256((TREE/path).read_bytes()).hexdigest() == digest, "host fixture changed")
    result = {}
    for group in manifest["groups"]:
        if not scope(group)["host_required"]:
            continue
        receipts = group["runner"].endswith("--receipts")
        suite = native.CASES if receipts else native.DEV_TURNS
        rows = [(i,*suite[i-1]) for i in group["native_indices"]]
        require([r[2] for r in rows] == group["turns"] and len({r[1] for r in rows})==1, "host selector mismatch")
        result[group["id"]] = receipts, rows
    require(len(result)==12 and sum(len(r) for _,r in result.values())==22, "host coverage")
    return result


def run(server, adapter, tmp, selected, emit):
    import public_web
    from tempfile import gettempdir
    tmp = Path(tmp).resolve()
    require(tmp != Path(gettempdir()).resolve() and server.DB.resolve()==tmp/"test.db"
            and server.PROJECT_DB.resolve()==tmp/"registry.db" and server.DEMAND is None
            and server.PORT != 38117 and adapter.ready(), "isolated host required")
    matrix = groups()
    require(selected and len(set(selected))==len(selected) and set(selected)<=matrix.keys(), "host selection")
    original = server.engine, server.PORT, public_web.fetch, public_web.network
    client = build_opener(ProxyHandler({}))
    prefix = uuid4().hex[:10]
    try:
        server.engine = adapter
        fixtures = Fixtures(server,tmp,prefix)
        with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:
            server.PORT = http.server_port
            base = f"http://127.0.0.1:{server.PORT}"
            thread = threading.Thread(target=http.serve_forever,daemon=True)
            thread.start()
            try:
                for key in selected:
                    receipts, rows = matrix[key]
                    if adapter.deadline-time.monotonic() < 12*len(rows):
                        break
                    before = native.entry_snapshot(server)
                    day = datetime.now(native.BJ).date()
                    kind = token = None
                    for turn,(index,owner,text,expected) in enumerate(rows):
                        payload = dict(session=prefix+owner,text=text)
                        if token:
                            payload["draftToken"] = token
                        req = Request(base+"/api/chat",json.dumps(payload).encode(),
                                      {"Origin":base,"Content-Type":"application/json"})
                        start = time.monotonic()
                        calls = len(adapter.calls)
                        if adapter.deadline <= start:
                            raise TimeoutError("host deadline")
                        with client.open(req,timeout=min(35,adapter.deadline-start)) as response:
                            events,first = read_events(response,start,deadline=adapter.deadline)
                        response_ms = round(1000*(time.monotonic()-start))
                        end = events[-1] if events else {}
                        proposal = end.get("toolProposal") or {}
                        actual = proposal.get("tool")
                        done = bool(end.get("done") and not any(e.get("discard") or e.get("error") for e in events))
                        result = dict(group=key,turn=turn,model=adapter.model,done=done,expected=expected,
                            actual=actual,first_ms=first,answer=displayed_text(events),query=proposal.get("query"),
                            attached=kind,accepted=end.get("draftAccepted"),calls=adapter.calls[calls:],
                            executed=False,verified=False,transport="synthetic")
                        result["proposalDiagnostics"] = proposal_diagnostics(end.get("proposalDiagnostics"))
                        issued = proposal.get("draftToken")
                        result["fresh_card"] = bool(isinstance(issued,str) and issued and issued!=token)
                        result["response_ms"] = response_ms
                        if receipts and done and expected and actual==expected:
                            receipt_start = time.monotonic()
                            try:
                                result.update(fixtures.verify(client,base,prefix+owner,proposal))
                            except (OSError,ValueError,KeyError,PermissionError) as exc:
                                result["receipt_error"] = type(exc).__name__
                            finally:
                                result["receipt_elapsed_ms"] = round(1000*(time.monotonic()-receipt_start))
                        changed = before != native.entry_snapshot(server)
                        result["entries_changed"] = changed
                        if not receipts and index in native.EXPECTED_SCOPES:
                            result["date_audit"] = native.date_audit(native.EXPECTED_SCOPES[index],day,proposal,token)
                        if not receipts and owner=="reminder":
                            result["reminder_audit"] = native.reminder_audit(turn,day,proposal,kind=="draft",changed)
                        result["elapsed_ms"] = round(1000*(time.monotonic()-start))
                        emit(result)
                        require(not changed, "unexpected host write")
                        kind,token = continuation(events)
            finally:
                http.shutdown()
                thread.join()
    finally:
        server.engine,server.PORT,public_web.fetch,public_web.network = original

def pending(folder, model, revision, matrix):
    """Resume whole groups only. Interrupted groups require explicit review."""
    seen = set()
    for path in sorted(folder.glob("pilot-*/host.jsonl")):
        lines = path.read_bytes().splitlines()
        require(lines, "empty host capture")
        meta = json.loads(lines[0])
        if meta["model"] != model or meta["revision"] != revision:
            continue
        require(meta["matrix"]==DIGEST, "wrong matrix")
        counts = {}
        for line in lines[1:]:
            row = json.loads(line)
            key = row["group"]
            require(key in matrix and row["model"]==model and row["turn"]==counts.get(key,0),
                    "invalid host sequence")
            counts[key] = row["turn"]+1
        for key,count in counts.items():
            require(count == len(matrix[key][1]) and key not in seen, "partial or duplicate host group")
            seen.add(key)
    return [key for key in matrix if key not in seen]


def revision():
    import subprocess
    require(not subprocess.check_output(["git","status","--porcelain"],cwd=TREE),"dirty host tree")
    # Documentation and progress commits must not reset paired measurements.
    tracked = subprocess.check_output(["git","ls-tree","-r","-z","HEAD"],cwd=TREE).split(b"\0")
    return runtime_digest(tracked)


def runtime_digest(tracked):
    def relevant(row):
        path = row.split(b"\t",1)[1]
        return not (path.endswith(b".md") or path.startswith((b"tests/",b"qa/evidence/")))
    return hashlib.sha256(b"\0".join(row for row in tracked if row and relevant(row))).hexdigest()


def worker(output, model, deadline, *, port=None, key=None, proc=None):
    import os
    import sys
    import tempfile
    from qa.model_window import ROOT
    from qa.p7_host_adapter import HostAdapter
    require(model in ("qwen","neutrino-2") and "server" not in sys.modules and "engine" not in sys.modules
            and not any(k.startswith("EVA_") for k in os.environ), "unclean host worker")
    rev = revision()
    selected = pending(output.parent,model,rev,groups())
    require(selected, "host trial complete")
    with tempfile.TemporaryDirectory(dir=output) as folder:
        tmp = Path(folder)
        os.environ.update(EVA_ENGINE_ASSETS=str(ROOT),EVA_CONTEXT="16384",EVA_PORT="0",
                          EVA_DB=str(tmp/"test.db"),EVA_PROJECT_DB=str(tmp/"registry.db"))
        import engine
        engine.ROOT=tmp
        (tmp/"state").mkdir()
        import server
        server.initialize()
        native = server.engine if model=="qwen" else None
        try:
            if native is not None:
                native.start()
                adapter = HostAdapter.qwen(native,deadline)
            else:
                adapter = HostAdapter.neutrino(port,key,proc,deadline)
            ready = time.monotonic()
            with (output/"host.jsonl").open("x",encoding="utf8") as out:
                def emit(row):
                    print(json.dumps(row,ensure_ascii=False),file=out,flush=True)
                emit(dict(model=model,revision=rev,matrix=DIGEST,context=8192,limit=512))
                run(server,adapter,tmp,selected,emit)
            return dict(ready=ready,calls=len(adapter.calls))
        finally:
            if native is not None:
                native.shutdown()
