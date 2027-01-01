"""Run standalone against a disposable project and the real workspace HTTP handler."""
import os
from pathlib import Path
import tempfile
import threading
from contextlib import closing
from playwright.sync_api import sync_playwright, expect


def run(root):
    os.environ.update(EVA_NO_MODEL="1", EVA_DB=str(root/"business.sqlite"),
                      EVA_PROJECT_DB=str(root/"projects.sqlite"), EVA_OFFICE_COPY_DIR="")
    import server
    assert server.DB == root/"business.sqlite" and server.PROJECT_DB == root/"projects.sqlite"
    server.initialize()
    folder = root/"project"
    folder.mkdir()
    file = folder/"example.txt"
    file.write_text("synthetic private body", encoding="utf8")
    key = server.PROJECTS.register("alice", "sample", str(folder))
    server.PROJECTS.select("alice", key)
    with closing(server.connect()) as db, db:
        db.execute("INSERT INTO memory_access VALUES('alice')")
    http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    server.PORT = http.server_port
    base = f"http://127.0.0.1:{http.server_port}"
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True, chromium_sandbox=True,
                args=["--disable-background-networking","--disable-sync"])
            ctx = browser.new_context(service_workers="block")
            ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
            page = ctx.new_page()
            page.set_default_timeout(4000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.add_init_script(f"if(location.origin==='{base}')localStorage.setItem('eva.activeSession','alice')")
            page.goto(base+"/agent")
            page.locator("#file-notice-start").click()
            def click(name):
                page.get_by_role("button",name=name,exact=True).first.click()
            box = page.locator("#file-list-result")
            expect(box).to_contain_text("example.txt")
            click("预览一次变化检查")
            expect(box).to_contain_text("确认开始检查")
            assert server.NOTICE_ACTIONS.entries["alice"][1].watch is None
            box.get_by_role("button",name="取消",exact=True).click()
            expect(box).to_contain_text("已取消")
            click("预览一次变化检查")
            click("确认开始检查")
            expect(box).to_contain_text("查看检查结果")
            watch = server.NOTICE_ACTIONS.entries["alice"][1].watch
            original = file.stat()
            os.utime(file, ns=(original.st_atime_ns,original.st_mtime_ns+2_000_000_000))
            with page.expect_response(lambda r:r.url==base+"/api/projects" and r.request.post_data_json.get("action")=="notice_check") as reply:
                click("查看检查结果")
            result = reply.value.json()
            assert reply.value.status==200 and result["state"] in ("pending","unread"), result
            assert "synthetic private body" not in box.inner_text()
            click("结束并撤销")
            expect(box).to_contain_text("已撤销")
            assert watch.closed and watch.observer.closed and not errors, errors
            click("预览一次变化检查")
            click("确认开始检查")
            expect(box).to_contain_text("查看检查结果")
            second = server.NOTICE_ACTIONS.entries["alice"][1].watch
            os.utime(file, ns=(original.st_atime_ns,original.st_mtime_ns+4_000_000_000))
            with page.expect_response(lambda r:r.url==base+"/api/projects" and r.request.post_data_json.get("action")=="notice_check") as check:
                click("查看检查结果")
            assert check.value.status == 200
            from datetime import datetime, timezone
            from goal_watch import eligible
            observed = datetime.fromisoformat(second.event["observed_at"])
            if eligible(observed) > datetime.now(timezone.utc):
                expect(box).to_contain_text("通知待送达")
                click("结束并撤销")
                expect(box).to_contain_text("已撤销")
                print("Quiet hours: deferred delivery verified, acknowledgement untested")
            else:
                expect(box).to_contain_text("标为已读")
                click("标为已读")
                expect(box).to_contain_text("已读，检查结束")
                assert second.closed and "alice" not in server.NOTICE_ACTIONS.entries
                with closing(server.connect()) as db:
                    assert db.execute("SELECT count(*) FROM file_notice_inbox WHERE opened=1").fetchone()[0]==1
            # A second tab switches the active workspace before or after consent.
            other = ctx.new_page()
            other.goto(base+"/agent")
            for approved in (False, True):
                click("预览一次变化检查")
                expect(box).to_contain_text("确认开始检查")
                if approved:
                    click("确认开始检查")
                    expect(box).to_contain_text("查看检查结果")
                previous = server.NOTICE_ACTIONS.entries["alice"][1]
                stale = dict(session="alice", action="notice_check", token=previous.active) if approved else dict(
                    session="alice", action="notice_decide", nonce=previous.pending[0], confirmed=True)
                action = "notice_revoke" if approved else "notice_decide"
                with page.expect_response(lambda r:r.url==base+"/api/projects" and
                                          r.request.post_data_json.get("action")==action) as cleanup:
                    other.evaluate("localStorage.setItem('eva.activeSession','bob')")
                assert cleanup.value.status == 200
                expect(box).to_be_empty()
                assert previous.pending is None and previous.watch is None
                assert "alice" not in server.NOTICE_ACTIONS.entries
                page.evaluate("""()=>{
                    window.restored = false;
                    function restored(e){
                        if(e.key==='eva.activeSession'&&e.newValue==='alice'){
                            window.restored=true;
                            window.removeEventListener('storage',restored);
                        }
                    }
                    window.addEventListener('storage',restored);
                }""")
                other.evaluate("localStorage.setItem('eva.activeSession','alice')")
                page.wait_for_function("window.restored")
                replay = ctx.request.post(base+"/api/projects", headers={"Origin":base}, data=stale)
                assert replay.status == 409, replay.status
                page.locator("#file-notice-start").click()
                expect(box).to_contain_text("example.txt")
            other.close()
            for leave in ("replace", "navigate"):
                click("预览一次变化检查")
                click("确认开始检查")
                expect(box).to_contain_text("查看检查结果")
                abandoned = server.NOTICE_ACTIONS.entries["alice"][1].watch
                if leave == "replace":
                    page.locator("#file-notice-start").click()
                else:
                    page.goto("about:blank")
                import time
                deadline = time.monotonic() + 3
                while not abandoned.closed and time.monotonic() < deadline:
                    time.sleep(.03)
                assert abandoned.closed and abandoned.observer.closed, leave
                if leave == "navigate":
                    page.goto(base+"/agent")
                    page.locator("#file-notice-start").click()
                expect(box).to_contain_text("example.txt")
            click("预览一次变化检查")
            expect(box).to_contain_text("确认开始检查")
            with closing(server.connect()) as db, db:
                db.execute("DELETE FROM memory_access WHERE session='alice'")
            click("确认开始检查")
            expect(box).to_contain_text("未能核实操作")
            assert server.NOTICE_ACTIONS.entries["alice"][1].watch is None and not errors, errors
            assert ctx.request.post(base+"/api/projects",headers={"Origin":"https://invalid.example"},
                data={"session":"alice","action":"kb_sources"}).status==403
            browser.close()
            print("Edge + HTTP + NTFS passed:",result["state"])
    finally:
        http.shutdown()
        http.server_close()
        thread.join()
        for _,controller in server.NOTICE_ACTIONS.entries.values():
            controller.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as tmp:
        run(Path(tmp))
