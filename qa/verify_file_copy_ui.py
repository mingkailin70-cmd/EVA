"""真实 Edge + 临时注册项目，手动本机选择部分由测试调用，不打开 Tk 窗口。"""
from pathlib import Path
import os, tempfile, threading
from contextlib import closing
from playwright.sync_api import sync_playwright, expect
from file_copy_picker import NativeFilePicker
from file_copy_registry import FileCopyRegistry
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",
        EVA_ENGINE_ASSETS=str(Path(__file__).resolve().parents[1]))
    import server as s
    s.initialize()
    d=base/"synthetic";d.mkdir()
    src=d/"source.txt";src.write_bytes(b"synthetic file copy")
    d2=base/"other";d2.mkdir();(d2/"second.txt").write_bytes(b"other")
    a=s.PROJECTS.register("alice","synthetic",str(d))
    b=s.PROJECTS.register("alice","other",str(d2))
    s.PROJECTS.select("alice",a)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    def acl(owner):
        with s.GOAL_HOST.lock:
            return None if owner in s.GOAL_HOST.access_pending else s.GOAL_HOST.version(owner)
    picker=NativeFilePicker()
    s.file_copies=FileCopyRegistry(picker,s.PROJECTS,acl)
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url=f"http://127.0.0.1:{s.PORT}"
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",chromium_sandbox=True)
            page=browser.new_page()
            page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(url+"/agent")
            def offer():
                with page.expect_response("**/api/agent/file-copy") as r:page.click("#file-copy-start")
                out=r.value.json();assert out["state"]=="await_native" and out["writes"]==0,out
                assert set(out)=={"id","state","writes"},out
                return out["id"]
            def request(payload):
                return page.request.post(url+"/api/agent/file-copy",data=payload,headers={"Origin":url})
            task=offer()
            assert list(d.iterdir())==[src]
            assert request({"session":"bob","action":"status","id":task}).status==409
            assert request({"session":"alice","action":"offer","path":str(src)}).status==409
            assert request({"session":"alice","action":"confirm","id":task,"path":str(src),"nonce":"x"}).status==409
            page.click("#file-copy-cancel")
            expect(page.locator("#file-copy-start")).to_be_enabled()
            assert request({"session":"alice","action":"status","id":task}).json()["state"]=="cancelled"
            assert list(d.iterdir())==[src]
            task=offer()
            try:picker.choose_local(task,d2/"second.txt","denied.txt")
            except PermissionError:pass
            else:raise AssertionError("off-scope root accepted")
            preview=picker.choose_local(task,src,"copy.txt")
            assert "token" not in preview and not (d/"copy.txt").exists()
            receipt=picker.confirm_local(task)
            expect(page.locator("#file-copy-start")).to_be_enabled()
            out=request({"session":"alice","action":"status","id":task}).json()
            assert out["state"]=="copied" and out["sha256"]==receipt["sha256"] and out["writes"]==1
            assert "filename" not in out and (d/"copy.txt").read_bytes()==src.read_bytes()
            assert request({"session":"alice","action":"cancel","id":task}).status==409
            task=offer()
            picker.choose_local(task,src,"stale.txt")
            s.PROJECTS.select("alice",b)
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("stale selection accepted")
            assert not (d/"stale.txt").exists()
            assert not errors,errors
            print("Edge",browser.version,"opaque offer/status/cancel; owner/path/confirm denied; no write before native; native copy verified; switch revoked; JS errors",len(errors))
            browser.close()
    finally:
        picker.shutdown();http.shutdown();http.server_close()
