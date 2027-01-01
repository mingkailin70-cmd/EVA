"""Exercise follow-up date revisions over local HTTP with synthetic unexecuted drafts."""
import json
import os
import tempfile
import threading
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path


def run(root):
    os.environ.update(EVA_NO_MODEL="1", EVA_DB=str(root/"test.sqlite"),
                      EVA_PROJECT_DB=str(root/"projects.sqlite"), EVA_OFFICE_COPY_DIR="")
    import server
    assert server.DB == root/"test.sqlite" and server.PROJECT_DB == root/"projects.sqlite"
    server.initialize()
    http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    server.PORT = http.server_port
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    def revise(token, expected=200):
        with closing(HTTPConnection("127.0.0.1", server.PORT, timeout=5)) as client:
            client.request("POST","/api/chat",json.dumps(dict(session="alice",draftToken=token,
                text="不是今天，而是明天")), {"Content-Type":"application/json",
                "Origin":f"http://127.0.0.1:{server.PORT}"})
            reply = client.getresponse()
            data = reply.read()
            assert reply.status == expected, (reply.status, data)
            return [json.loads(line) for line in data.splitlines()]
    try:
        with closing(server.connect()) as db:
            epoch = server.session_memory.epoch(db,"alice")
            before = db.execute("SELECT count(*) FROM entries").fetchone()[0]
        for tool in (*server.chat_capabilities.AGENDA,"plan.review"):
            token = server.DRAFTS.issue("alice",dict(tool=tool,query="今天"),epoch)
            events = revise(token)
            assert "尚未执行" in events[0]["text"]
            result = events[-1]
            assert result["done"] and result["draftAccepted"]
            if tool == "plan.review":
                assert result["toolProposal"] is None and result["scopeChoices"] == ["今天"]
            else:
                draft = result["toolProposal"]
                assert draft["query"]=="明天" and draft["tool"]==tool and draft["draftToken"]!=token
            revise(token,409)
        with closing(server.connect()) as db:
            assert before == db.execute("SELECT count(*) FROM entries").fetchone()[0]
        print("HTTP revision, clarification and replay checks passed")
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as tmp:
        run(Path(tmp))
