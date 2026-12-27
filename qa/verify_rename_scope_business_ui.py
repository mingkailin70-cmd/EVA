"""Normal two-project file workbench scope changes; synthetic files only."""
from pathlib import Path
import sys,os,tempfile,threading,json,hashlib
from contextlib import closing
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
from file_copy_port import read_pinned
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_FILE_RENAME="1")
    import server as s
    s.initialize()
    a=base/"project-a";b=base/"project-b";a.mkdir();b.mkdir()
    a_src=a/"report-draft.txt";a_new=a/"report-reviewed.txt";a_src.write_text("Synthetic old report A.",encoding="utf8")
    b_src=b/"report-draft.txt";b_new=b/"report-copy.txt";b_src.write_text("Synthetic new report B.",encoding="utf8")
    a_id,a_data=read_pinned(a,a_src.name);b_id,b_data=read_pinned(b,b_src.name)
    a_sha=hashlib.sha256(a_data).hexdigest();b_sha=hashlib.sha256(b_data).hexdigest()
    ka=s.PROJECTS.register("alice","synthetic A",str(a));kb=s.PROJECTS.register("alice","synthetic B",str(b));s.PROJECTS.select("alice",ka)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    def acl(owner):
        with s.GOAL_HOST.lock:return None if owner in s.GOAL_HOST.access_pending else s.GOAL_HOST.version(owner)
    picker=NativeFilePicker();s.file_copies=FileCopyRegistry(picker,s.PROJECTS,acl)
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start();url=f"http://127.0.0.1:{s.PORT}"
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",chromium_sandbox=True)
            page=browser.new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)));page.goto(url+"/agent")
            def request(body):return page.request.post(url+"/api/agent/file-copy",data={"session":"alice",**body},headers={"Origin":url})
            def offer():
                with page.expect_response("**/api/agent/file-copy") as r:page.click("#file-copy-start")
                out=r.value.json();assert out["state"]=="await_native" and out["writes"]==0
                return out["id"]
            def terminal(task,state,writes):
                expect(page.locator("#file-copy-start")).to_be_enabled()
                out=request(dict(action="status",id=task)).json()
                assert out["state"]==state and out["writes"]==writes,out
                return out
            def local(task,src,dst,mode,expected,approve=True,warn=False):
                viewed=[]
                def yes(title,text,**kw):
                    assert src.exists() and not dst.exists()
                    assert src.name in text and dst.name in text and expected in text
                    viewed.append(text);return approve
                with patch("tkinter.filedialog.askopenfilename",return_value=str(src)),patch("tkinter.simpledialog.askstring",side_effect=[dst.name,mode]),patch("tkinter.messagebox.askyesno",side_effect=yes),patch("tkinter.messagebox.showinfo") as done,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    assert warning.call_count==int(warn) and done.call_count==int(approve and not warn)
                    assert len(viewed)==int(not warn)
            def select(key):
                expect(page.locator("#project-picker")).to_be_enabled()
                page.select_option("#project-picker",key)
                with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="select") as resp:
                    page.click("#project-select")
                assert resp.value.ok and s.PROJECTS.selected("alice")==key
            t=offer();local(t,a_src,a_new,"rename",a_sha)
            assert terminal(t,"renamed",1)["sha256"]==a_sha and read_pinned(a,a_new.name)==(a_id,a_data)
            expect(page.locator("#file-copy-state")).to_contain_text(a_sha)
            select(kb)
            stale_visible=a_sha in page.locator("#file-copy-state").inner_text()
            assert not stale_visible
            expect(page.locator("#file-copy-state")).to_contain_text("旧回执已清除")
            # New project, ordinary visible Undo menu: there is no undo history for B.
            t=offer();local(t,b_src,b_new,"undo",b_sha,approve=False,warn=True)
            assert terminal(t,"cancelled",0)["writes"]==0 and not b_new.exists() and not picker.rename_receipts
            # Switch back, prepare a normal new copy then change scope before local selection.
            select(ka)
            t=offer();copy_name=a/"other-copy.txt"
            with page.expect_response(lambda r:r.url.endswith("/api/agent/file-copy") and r.request.post_data_json.get("action")=="cancel") as r:select(kb)
            assert r.value.json()["state"]=="cancelled" and not copy_name.exists()
            expect(page.locator("#file-copy-start")).to_be_enabled()
            assert terminal(t,"cancelled",0)["writes"]==0
            t=offer();local(t,b_src,b_new,"copy",b_sha)
            assert terminal(t,"copied",1)["sha256"]==b_sha
            assert read_pinned(a,a_new.name)==(a_id,a_data) and not a_src.exists() and list(a.iterdir())==[a_new]
            assert read_pinned(b,b_src.name)==(b_id,b_data) and b_new.read_bytes()==b_data and len(list(b.iterdir()))==2
            assert not picker.rename_receipts and not errors
            print(json.dumps(dict(state="pass",edge=browser.version,old_scope_sha=a_sha,new_scope_sha=b_sha,old_identity_content_retained=True,old_undo_cleared_new_scope=True,new_user_fixture_confirmation=True,scope_event_cancel_zero_files=True,independent_new_copy=True,old_completion_visible_after_switch=stale_visible,js_errors=len(errors)),ensure_ascii=True))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
