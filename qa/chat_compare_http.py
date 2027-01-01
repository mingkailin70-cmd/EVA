"""Run standalone with synthetic selections, isolated DB and real loopback HTTP."""
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
import json
import os
import tempfile
import threading


def check(root):
    os.environ.update(EVA_NO_MODEL="1", EVA_DB=str(root/"main.db"), EVA_PROJECT_DB=str(root/"projects.db"))
    import server as s
    from tests.test_chat_numeric_compare import ChatNumericCompareTest, TOOL
    s.initialize()
    case = ChatNumericCompareTest()
    case.setUp()
    try:
        s.PROJECTS = case.store
        with closing(s.connect()) as db:
            epoch = s.session_memory.epoch(db, "alice")
        with s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler) as http:
            s.PORT = http.server_port
            threading.Thread(target=http.serve_forever,daemon=True).start()

            def post(path, data):
                with closing(HTTPConnection("127.0.0.1",s.PORT,timeout=5)) as client:
                    client.request("POST","/api/chat/"+path,json.dumps(data),{
                        "Content-Type":"application/json","Origin":f"http://127.0.0.1:{s.PORT}"})
                    response = client.getresponse()
                    return response.status,json.loads(response.read())

            for confirmed in (False, True):
                body = dict(case.issue(),session="alice",tool=TOOL)
                body["draftToken"] = s.DRAFTS.issue("alice",dict(tool=TOOL,query=body["query"]),epoch)
                code, review = post("prepare",body)
                assert code == 200 and review["state"] == "await_consent", (code,review)
                decision = dict(session="alice",requestId=review["requestId"],confirmed=confirmed)
                assert post("compare",dict(decision, session="other"))[0] == 409
                code, receipt = post("compare",decision)
                assert code == 200 and receipt["writes"] == 0, (code,receipt)
                assert post("compare",decision)[0] == 409
                if confirmed:
                    assert any(x.get("key")=="A" and x["delta"]=="0.2" for x in receipt["pairs"])
                else:
                    assert receipt["state"] == "dismissed"
            http.shutdown()
            print("PASS isolated HTTP CSV/XLSX: preview, cancel, exact delta, replay, owner")
    finally:
        case.doCleanups()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
