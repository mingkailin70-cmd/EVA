"""真实 NTFS/Edge + 脚本本机确认，不打开用户窗口。"""
from pathlib import Path
import os,tempfile,threading
from contextlib import closing
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp);os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(Path(__file__).resolve().parents[1]))
    import server as s
    s.initialize()
    d=base/"project";d.mkdir();src=d/"source.txt";src.write_bytes(b"synthetic")
    d2=base/"other";d2.mkdir();(d2/"other.txt").write_bytes(b"other")
    a=s.PROJECTS.register("alice","project",str(d));b=s.PROJECTS.register("alice","other",str(d2))
    s.PROJECTS.select("alice",a)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    def acl(owner):
        with s.GOAL_HOST.lock:
            return None if owner in s.GOAL_HOST.access_pending else s.GOAL_HOST.version(owner)
    picker=NativeFilePicker();s.file_copies=FileCopyRegistry(picker,s.PROJECTS,acl)
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url=f"http://127.0.0.1:{s.PORT}"
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",chromium_sandbox=True)
            page=browser.new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(url+"/agent")
            def request(data,owner="alice"):
                return page.request.post(url+"/api/agent/file-copy",data={"session":owner,**data},headers={"Origin":url})
            def offer():
                with page.expect_response(lambda r:r.url.endswith("/api/agent/file-copy") and r.request.post_data_json.get("action")=="offer_directory") as resp:
                    page.click("#directory-create-start")
                receipt=resp.value.json();assert set(receipt)=={"id","state","writes"} and receipt["state"]=="await_native"
                return receipt["id"]
            def terminal(task,state,writes=None):
                r=request(dict(action="status",id=task)).json()
                assert r["state"]==state,r
                if writes is None:assert "writes" not in r,r
                else:assert r["writes"]==writes,r
                expect(page.locator("#directory-create-start")).to_be_enabled()
            task=offer()
            assert list(d.iterdir())==[src]
            assert request(dict(action="offer_directory",name="forged")).status==409
            assert request(dict(action="status",id=task),"bob").status==409
            assert request(dict(action="confirm",id=task,name="forged")).status==409
            assert request(dict(action="offer")).status==409
            try:picker.choose_local(task,src,"forged.txt")
            except PermissionError:pass
            else:raise AssertionError("directory token accepted file operation")
            for bad in ("..","a/b","C:\\absolute","CON","LPT¹","x. ","x:y"):
                try:picker.choose_directory_local(task,bad)
                except ValueError:pass
                else:raise AssertionError("invalid name accepted")
            with patch("tkinter.simpledialog.askstring",return_value="New"),patch("tkinter.messagebox.askyesno",return_value=False):
                choose_file_dialog(picker,task,None)
            terminal(task,"cancelled",0);assert not (d/"New").exists()
            task=offer();preview=picker.choose_directory_local(task,"New")
            assert preview=={"target":"New"} and list(d.iterdir())==[src]
            receipt=picker.confirm_local(task);assert receipt["state"]=="created"
            terminal(task,"created",1);assert (d/"New").is_dir() and not list((d/"New").iterdir())
            assert request(dict(action="cancel",id=task)).status==409
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("replay")
            task=offer();picker.choose_directory_local(task,"Raced")
            (d/"Raced").mkdir();(d/"Raced"/"existing.txt").write_bytes(b"existing")
            try:picker.confirm_local(task)
            except FileExistsError:pass
            else:raise AssertionError("overwrote existing")
            terminal(task,"unverified");assert (d/"Raced"/"existing.txt").read_bytes()==b"existing"
            task=offer();picker.choose_directory_local(task,"Stale")
            s.PROJECTS.select("alice",b)
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("stale selection accepted")
            terminal(task,"unverified");assert not (d/"Stale").exists() and not (d2/"Stale").exists()
            s.PROJECTS.select("alice",a)
            task=offer();picker.choose_directory_local(task,"Uncertain")
            import directory_create as dc
            actual_open=dc.open_checked
            def lost_readback(path,is_dir=False):
                if Path(path)==d/"Uncertain":raise OSError("injected post-mkdir readback loss")
                return actual_open(path,is_dir)
            with patch.object(dc,"open_checked",side_effect=lost_readback):
                try:picker.confirm_local(task)
                except OSError:pass
                else:raise AssertionError("unknown receipt accepted")
            terminal(task,"unverified");assert (d/"Uncertain").is_dir()
            assert "writes" not in request(dict(action="cancel",id=task)).json()
            task=offer();picker.choose_directory_local(task,"Revoked")
            with closing(s.connect()) as db,db:db.execute("delete from memory_access where session='alice'")
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("revoked ACL accepted")
            terminal(task,"unverified");assert not (d/"Revoked").exists()
            assert src.read_bytes()==b"synthetic" and not errors,errors
            print("Edge",browser.version,"native offer only, invalid path/name/owner/replay denied, decline no mkdir, confirmed new empty directory, no-replace race, project switch and ACL revoke denied, post-mkdir readback loss unverified, 0 JS errors")
            browser.close()
    finally:picker.shutdown();http.shutdown();http.server_close()
