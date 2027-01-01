"""Real chat UI + HTTP with a disposable registered project and simulated search transport."""
from contextlib import closing
from pathlib import Path
import json
import os
import tempfile
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect


def run(tmp):
    os.environ.update(EVA_NO_MODEL="1",EVA_DB=str(tmp/"test.db"),EVA_PROJECT_DB=str(tmp/"registry.db"),
                      EVA_OFFICE_COPY_DIR="")
    import server
    from qa.chat_receipts import Fixtures
    assert server.DB==tmp/"test.db" and server.PROJECT_DB==tmp/"registry.db"
    server.initialize()
    fixtures=Fixtures(server,tmp,"probe")
    project=server.PROJECTS.register("default","synthetic",str(fixtures.source.parent))
    server.PROJECTS.select("default",project)
    with closing(server.connect()) as db,db:
        db.execute("INSERT INTO memory_access VALUES('default')")
    class Script:
        def can_accept(self):
            return True

        def stream(self,stop,load):
            load()
            yield "@EVA:"+json.dumps(dict(tool=self.tool,query=self.query))
    script=Script()
    http=server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
    server.PORT=http.server_port
    base=f"http://127.0.0.1:{server.PORT}"
    thread=threading.Thread(target=http.serve_forever,daemon=True)
    thread.start()
    try:
        with patch.object(server,"model_port",return_value=script),sync_playwright() as pw:
            browser=pw.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,
                args=["--disable-background-networking","--disable-sync"])
            ctx=browser.new_context(service_workers="block")
            ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
            page=ctx.new_page()
            page.set_default_timeout(4500)
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(base+"/")
            for tool,query,prompt,button,proof in [
                ("project.search_passages","验收标准","查登记项目里的验收标准","同意本次读取","QA709"),
                ("web.search","Python docs","搜索 Python docs","确认搜索","Fixture QA502")]:
                script.tool,script.query=tool,query
                page.locator("#query").fill(prompt)
                page.locator("#send").click()
                with page.expect_response(lambda r:r.url==base+"/api/chat/prepare") as response:
                    page.get_by_role("button",name="核对范围",exact=True).click()
                result=response.value
                assert result.status==200, result.body()
                assert not fixtures.calls
                repeat=ctx.request.post(base+"/api/chat/prepare",headers={"Origin":base},data=result.request.post_data_json)
                assert repeat.status==409,repeat.status
                page.get_by_role("button",name=button,exact=True).click()
                expect(page.locator("#chat")).to_contain_text(proof)
            assert fixtures.calls==["Python docs"] and not errors,(fixtures.calls,errors)
            browser.close()
            print("Chat to project and synthetic search receipts passed")
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as d:
        run(Path(d))
