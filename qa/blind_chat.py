"""Dot-only JSONL runner. Invoke only under the external exclusive-window controller."""
import argparse
from http.server import HTTPServer
import secrets
import threading
import json
from pathlib import Path
import tempfile
import time
from urllib.request import Request
from uuid import uuid4

from qa.native_chat_batch import batch
from qa.decode_metrics import completed_stream, continuation, displayed_text


class Blind:
    def __init__(self, source, output):
        self.groups = {}
        for line in source.read_text(encoding="utf-8-sig").splitlines():
            row = json.loads(line)
            key, turns = row["id"], row["turns"]
            if (set(row) != {"id", "turns"} or not isinstance(key, str)
                    or not key.strip() or key in self.groups or not isinstance(turns, list)
                    or not turns or not all(isinstance(t, str) and 0 < len(t.strip()) <= 1000
                                            and not t.strip().startswith("助理：") for t in turns)):
                raise ValueError("invalid blind group")
            self.groups[key] = turns
        if not 1 <= len(self.groups) <= 14:
            raise ValueError("expected 1–14 groups")
        self.output = output
        self.completed = self.count = 0

    def summary(self):
        return dict(groups=len(self.groups), completed=self.completed, turns=self.count)

    def run_isolated(self, server, client, tmp, deadline):
        secret = secrets.token_hex(32)

        class Restricted(server.Handler):
            def do_GET(self):
                self.send_error(404)

            def do_POST(self):
                if self.path != "/api/chat" or self.headers.get("X-Batch") != secret:
                    self.send_error(403)
                    return
                super().do_POST()

        # One synchronous handler at a time. Close it before changing the DB.
        for key, turns in self.groups.items():
            if deadline - time.monotonic() < 5:
                return
            server.DB = tmp / (uuid4().hex + ".db")
            server.initialize()
            with HTTPServer(("127.0.0.1", 0), Restricted) as http:
                server.PORT = http.server_port
                base = f"http://127.0.0.1:{server.PORT}"
                worker = threading.Thread(target=http.serve_forever, args=(0.05,), daemon=True)
                worker.start()
                try:
                    if not self.group(client, base, deadline, key, turns, secret):
                        return
                    self.completed += 1
                finally:
                    http.shutdown()
                    worker.join()

    def group(self, client, base, deadline, key, turns, secret):
        session, token, kind = uuid4().hex, None, None
        for index, question in enumerate(turns, 1):
            remaining = deadline - time.monotonic()
            if remaining < 5:
                return
            body = dict(session=session, text=question.strip())
            if token:
                body["draftToken"] = token
            request = Request(base + "/api/chat", json.dumps(body, ensure_ascii=False).encode(),
                              {"X-Batch": secret, "Origin": base, "Content-Type": "application/json"})
            start = time.monotonic()
            record = dict(id=key, turn=index, status="incomplete")
            try:
                with client.open(request, timeout=min(35, remaining)) as stream:
                    events = [json.loads(line) for line in stream]
                end = events[-1] if events else {}
                if completed_stream(events):
                    proposal = dict(end.get("toolProposal") or {})
                    proposal.pop("draftToken", None)
                    record.update(status="done", answer=displayed_text(events),
                                  replaced=any(e.get("replaceText") is True for e in events),
                                  priorContext=kind, contextAccepted=end.get("draftAccepted") is True,
                                  proposal=proposal, firstMs=end.get("firstMs"),
                                  model=end.get("model"), tools=end.get("tools", []),
                                  diagnostics=end.get("proposalDiagnostics"))
                    kind, token = continuation(events)
            except (OSError, ValueError) as exc:
                record["status"] = type(exc).__name__
            record["elapsedMs"] = round((time.monotonic()-start)*1000)
            print(json.dumps(record, ensure_ascii=False), file=self.output, flush=True)
            self.count += 1
            if record["status"] != "done":
                return
        return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as output, tempfile.TemporaryDirectory() as tmp:
        batch(Path(tmp), isolated=Blind(args.source, output))
