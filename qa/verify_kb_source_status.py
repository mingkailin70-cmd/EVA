"""Real workbench: explicit read-only pre-refresh status, approved identities only."""
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import os,sys,tempfile,threading,json,hashlib,ctypes
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp);browser_temp=base/"browser-temp";browser_temp.mkdir()
    os.environ.update(TEMP=str(browser_temp),TMP=str(browser_temp),EVA_DB=str(base/"main.db"),
        EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root))
    import server as s
    import registered_file_list as listing
    s.initialize()
    def unexpected(*args,**kwargs):raise AssertionError("model forbidden")
    s.AGENT._planner=unexpected;s.model_port=unexpected
    d=base/"project-a";d.mkdir()
    names=["stable.txt","modified.txt","missing.txt","replaced.txt","hidden.txt","oversize.txt"]
    for name in names:(d/name).write_bytes(("registered-"+name).encode())
    initial={name:sha(d/name) for name in names}
    d2=base/"project-b";d2.mkdir();(d2/"other.txt").write_bytes(b"second project")
    project=s.PROJECTS.register("alice","A",str(d));second=s.PROJECTS.register("alice","B",str(d2))
    s.PROJECTS.select("alice",project)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    def registration():
        with closing(s.PROJECTS.connect(True)) as db:
            r=s.PROJECTS._row(db,"alice",project)
            return (r["gen"],r["manifest"],r["record_count"],
                tuple(x[0] for x in db.execute("SELECT body FROM project_passages WHERE project=? ORDER BY pos",(project,))))
    initial_registration=registration()
    (d/"modified.txt").write_bytes(b"changed-secret-value")
    (d/"missing.txt").unlink()
    (d/"replaced.txt").rename(base/"old-replaced.txt")
    (d/"replaced.txt").write_bytes(b"new-identity-secret")
    fake_sha=sha(d/"replaced.txt")
    assert ctypes.windll.kernel32.SetFileAttributesW(str(d/"hidden.txt"),2)
    (d/"oversize.txt").write_bytes(b"x"*(4*1024*1024+1))
    (d/"new-unregistered.txt").write_bytes(b"new-unregistered-secret")
    modified_sha=sha(d/"modified.txt")
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start();origin=f"http://127.0.0.1:{s.PORT}"
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,args=["--disable-background-networking","--disable-component-update","--no-first-run"])
            context=browser.new_context();blocked=[];errors=[];dialogs=[];check_requests=[]
            def only_loopback(route):
                if route.request.url.startswith(origin+"/"):route.continue_()
                else:blocked.append(route.request.url.split("?")[0]);route.abort()
            context.route("**/*",only_loopback)
            page=context.new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')");page.set_default_timeout(10000)
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.on("request",lambda r:check_requests.append(r.post_data_json) if r.url.endswith("/api/projects") and r.method=="POST" and r.post_data_json.get("action")=="kb_source_status" else None)
            def dialog(dlg):
                dialogs.append(dlg.message)
                if len(dialogs)==1:dlg.dismiss()
                else:dlg.accept()
            page.on("dialog",dialog)
            page.goto(origin+"/agent");expect(page.locator("#project-picker option")).to_have_count(2)
            # Cancel the explicit prompt: no status request, no stale display.
            page.click("#file-index-status");assert not check_requests
            expect(page.locator("#file-list-result")).to_be_empty()
            with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="kb_source_status") as response:
                page.click("#file-index-status")
            assert response.value.status==200,response.value.text()
            result=response.value.json();assert result["state"]=="registered_source_status" and result["writes"]==0
            by={r["file"]:r for r in result["files"]}
            assert {k:v["state"] for k,v in by.items()}=={"stable.txt":"unchanged","modified.txt":"modified","missing.txt":"missing","replaced.txt":"replaced","oversize.txt":"unavailable"},by
            assert result["omitted"]==1 and set(by).isdisjoint({"hidden.txt","new-unregistered.txt","other.txt"})
            assert all(v["indexedSha256"]==initial[k] for k,v in by.items())
            assert by["stable.txt"]["observedSha256"]==initial["stable.txt"] and by["modified.txt"]["observedSha256"]==modified_sha
            assert all(by[k]["observedSha256"] is None for k in ("replaced.txt","missing.txt","oversize.txt"))
            text=json.dumps(result)
            for forbidden in (fake_sha,"new-identity-secret","changed-secret-value","hidden.txt","new-unregistered.txt","other.txt",str(d)):assert forbidden not in text,forbidden
            out=page.locator("#file-list-result")
            expect(out).to_contain_text("同一原件内容已变化");expect(out).to_contain_text("原路径缺失")
            expect(out).to_contain_text("原路径身份已替换");expect(out).to_contain_text("暂不可核对")
            expect(out).to_contain_text(modified_sha);expect(out).not_to_contain_text("hidden.txt")
            expect(page.locator("#file-list-state")).to_contain_text("未更新索引")
            assert registration()==initial_registration
            def request(data):return page.request.post(origin+"/api/projects",data=data,headers={"Origin":origin})
            wrong=request(dict(session="bob",action="kb_source_status"))
            assert wrong.status==409 and "stable.txt" not in wrong.text()
            extra=request(dict(session="alice",action="kb_source_status",path=str(d2)))
            assert extra.status>=400 and "other.txt" not in extra.text()
            # Exact preexisting endpoint contract still contains only usual metadata keys.
            regular=request(dict(session="alice",action="file_list")).json()
            assert regular["state"]=="observed_directory" and all(set(row) in ({"name","kind","bytes"},{"name","kind"}) for row in regular["files"])
            # Real user switches projects via the existing selector; previous results must clear.
            page.select_option("#project-picker",value=second)
            with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="select") as r:page.click("#project-select")
            assert r.value.ok
            expect(out).to_be_empty()
            with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="kb_source_status") as response2:page.click("#file-index-status")
            assert response2.value.ok
            second_body=response2.value.json()
            assert [r["file"] for r in second_body["files"]]==["other.txt"]
            expect(out).to_contain_text("other.txt");expect(out).not_to_contain_text("stable.txt")
            # Newly revoked owner cannot read the selected project.
            with closing(s.connect()) as db,db:db.execute("delete from memory_access where session='alice'")
            denied=request(dict(session="alice",action="kb_source_status"))
            assert denied.status==409 and "other.txt" not in denied.text()
            assert registration()==initial_registration and sha(d/"stable.txt")==initial["stable.txt"] and sha(d/"modified.txt")==modified_sha
            assert sha(d/"replaced.txt")==fake_sha and not blocked and not errors
            print(json.dumps({"baseline":"698dc6e4de78d28c42d5476485fb73edafd5e23d8bd5fd5e400bd7c7ab33c0c8","browser":browser.version,
                "firstPromptCancelledNoRequest":True,"explicitStatusReads":len(check_requests),"result":result,"modifiedSha":modified_sha,"replacementDigestNotReturned":True,
                "legacyFileListState":regular["state"],"secondProject":second_body,"wrongOwner":wrong.status,"extraPath":extra.status,"revoked":denied.status,
                "indexUnchanged":True,"originalsUnchangedByStatus":True,"modelCalls":0,"externalRequests":len(blocked),"jsErrors":len(errors)},ensure_ascii=True,indent=2),flush=True)
            browser.close()
    finally:
        http.shutdown();http.server_close()
        ctypes.windll.kernel32.SetFileAttributesW(str(d/"hidden.txt"),128)
