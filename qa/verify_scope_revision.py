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
    def revise(token, expected=200, text="不是今天，而是明天"):
        with closing(HTTPConnection("127.0.0.1", server.PORT, timeout=5)) as client:
            client.request("POST","/api/chat",json.dumps(dict(session="alice",draftToken=token,
                text=text)), {"Content-Type":"application/json",
                "Origin":f"http://127.0.0.1:{server.PORT}"})
            reply = client.getresponse()
            data = reply.read()
            assert reply.status == expected, (reply.status, data)
            return [json.loads(line) for line in data.splitlines()]
    try:
        with closing(server.connect()) as db:
            epoch = server.session_memory.epoch(db,"alice")
            before = db.execute("SELECT count(*) FROM entries").fetchone()[0]
        from unittest.mock import patch
        class WrongScope:
            def can_accept(self):
                return True

            def stream(self, stop, load):
                load()
                yield '@EVA:{"tool":"tasks.list","query":"今天"}'

        with patch.object(server, "model_port", return_value=WrongScope()):
            events = revise(None, text="列出明天尚未到期的定时待办")
            from playwright.sync_api import sync_playwright, expect
            base = f"http://127.0.0.1:{server.PORT}"
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,
                    args=["--disable-background-networking","--disable-sync"])
                ctx = browser.new_context(service_workers="block")
                ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
                page = ctx.new_page()
                page.set_default_timeout(4000)
                requests = []
                page.on("request",lambda r:requests.append(r.url) if r.method=="POST" else None)
                page.goto(base+"/")
                page.locator("#query").fill("明天有哪些定时待办？")
                page.locator("#send").click()
                page.get_by_role("button",name="填入明天",exact=True).click()
                expect(page.locator("#query")).to_have_value("明天")
                assert requests.count(base+"/api/chat")==1
                with page.expect_response(lambda r:r.url==base+"/api/chat") as reply:
                    page.locator("#send").click()
                card = json.loads(reply.value.body().splitlines()[-1])["toolProposal"]
                assert card["query"]=="明天" and card["tool"]=="tasks.list"
                expect(page.locator("body")).to_contain_text("范围为"+card["dateLabel"])
                assert base+"/api/chat/agenda" not in requests
                browser.close()
                print("Edge scope choice and preview passed")
        last = events[-1]
        assert last.get("clarificationToken") and not last.get("toolProposal"), events
        assert last["proposalDiagnostics"]["scope_reason"] == "date_scope_conflict"
        corrected = revise(last["clarificationToken"])[-1]["toolProposal"]
        assert corrected["tool"] == "tasks.list" and corrected["query"] == "明天"
        revise(last["clarificationToken"],409)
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
