"""真实 Edge、临时 SQLite 和 NTFS 项目，只读文件元信息验证。"""
from pathlib import Path
from contextlib import closing
import os, tempfile, threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
import registered_file_list as listing
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",
        EVA_ENGINE_ASSETS=str(Path(__file__).resolve().parents[1]))
    import server as s
    s.initialize()
    d=base/"project";d.mkdir();src=d/"source.txt";src.write_bytes(b"private synthetic text")
    d2=base/"second";d2.mkdir();(d2/"different.txt").write_bytes(b"second")
    project=s.PROJECTS.register("alice","synthetic",str(d));second=s.PROJECTS.register("alice","other",str(d2))
    s.PROJECTS.select("alice",project)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    # 新下载文件无需重新索引即可看到，不读正文；硬链接省略、子目录不递归。
    (d/"download.pdf").write_bytes(b"not parsed")
    nested=d/"nested";nested.mkdir();(nested/"secret-name.txt").write_bytes(b"nested")
    os.link(d/"download.pdf",d/"hardlink.pdf")
    (d/"new.pdf").write_bytes(b"new metadata")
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
            def request(data): return page.request.post(url+"/api/projects",data=data,headers={"Origin":url})
            with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="file_list") as resp:page.click("#file-list-start")
            r=resp.value.json()
            assert r["state"]=="observed_directory" and r["writes"]==0,r
            names={x["name"]:x for x in r["files"]}
            assert names=={"nested":{"name":"nested","kind":"directory"},"new.pdf":{"name":"new.pdf","kind":"file","bytes":12},"source.txt":{"name":"source.txt","kind":"file","bytes":22}},names
            assert r["omitted"]==2 and str(d) not in str(r) and "private synthetic text" not in str(r)
            expect(page.locator("#file-list-result")).to_contain_text("new.pdf")
            assert "secret-name.txt" not in page.locator("#file-list-result").inner_text()
            assert request(dict(session="bob",action="file_list")).status==409
            assert request(dict(session="alice",action="file_list",path=str(d2))).status>=400
            old=listing.snapshot
            def switched(*args):
                out=old(*args)
                s.PROJECTS.select("alice",second)
                return out
            with patch.object(listing,"snapshot",side_effect=switched):
                r=request(dict(session="alice",action="file_list"))
            assert r.status==409 and "source.txt" not in r.text(),(r.status,r.text())
            page.evaluate("window.dispatchEvent(new Event('eva.projectRegistryChanged'))")
            assert not page.locator("#file-list-result").inner_text()
            r=request(dict(session="alice",action="file_list")).json()
            assert [x["name"] for x in r["files"]]==["different.txt"]
            with closing(s.connect()) as db,db:db.execute("delete from memory_access where session='alice'")
            assert request(dict(session="alice",action="file_list")).status==409
            assert not errors,errors
            assert src.read_bytes()==b"private synthetic text"
            print("Edge",browser.version,"live top-level metadata, no content/path/recurse, hardlinks omitted, wrong owner/path/ACL denied, first-byte project switch denied, zero JS errors")
            browser.close()
    finally: http.shutdown();http.server_close()
