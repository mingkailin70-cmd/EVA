
"""Complete native rename and independently consented undo, synthetic NTFS only."""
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
    d=base/"synthetic";d.mkdir()
    src=d/"estimate-draft.txt";new=d/"estimate-reviewed.txt";data=b"Synthetic estimate; no personal data."
    src.write_bytes(data);original_id,original=read_pinned(d,src.name);assert original==data
    digest=hashlib.sha256(data).hexdigest()
    key=s.PROJECTS.register("alice","synthetic file task",str(d));s.PROJECTS.select("alice",key)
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
                assert src.name not in json.dumps(out) and new.name not in json.dumps(out) and "file_id" not in out
                return out
            def local(task,old,target,mode,confirm):
                viewed=[]
                def yes(title,text,**kw):
                    assert old.exists() and not target.exists()
                    assert old.name in text and target.name in text and digest in text
                    viewed.append(text);return confirm
                with patch("tkinter.filedialog.askopenfilename",return_value=str(old)),patch("tkinter.simpledialog.askstring",side_effect=[target.name,mode]),patch("tkinter.messagebox.askyesno",side_effect=yes),patch("tkinter.messagebox.showinfo") as done,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    warning.assert_not_called();assert len(viewed)==1 and done.call_count==int(confirm)
            t=offer();local(t,src,new,"rename",False)
            assert terminal(t,"cancelled",0)["writes"]==0 and src.exists() and not new.exists()
            t=offer();local(t,src,new,"rename",True)
            moved=terminal(t,"renamed",1)
            assert moved["sha256"]==digest and not src.exists() and read_pinned(d,new.name)==(original_id,data)
            assert len(list(d.iterdir()))==1
            # New task/new local consent; undo is not an implicit side effect of the first receipt.
            t=offer();local(t,new,src,"undo",False)
            assert terminal(t,"cancelled",0)["writes"]==0 and new.exists() and not src.exists()
            t=offer();local(t,new,src,"undo",True)
            restored=terminal(t,"rename_undone",1)
            assert restored["sha256"]==digest and src.exists() and not new.exists()
            assert read_pinned(d,src.name)==(original_id,data) and len(list(d.iterdir()))==1
            assert not picker.rename_receipts and not errors
            print(json.dumps(dict(state="pass",edge=browser.version,source_sha256=digest,initial_identity=original_id,rename_verified=True,undo_verified=True,separate_user_fixture_tickets=True,declined_rename_writes=0,declined_undo_writes=0,original_content_and_identity_restored=True,one_file=True,browser_private_receipt_hidden=True,js_errors=len(errors)),ensure_ascii=True))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
