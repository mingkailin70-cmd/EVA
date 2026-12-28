"""Edge + actual registry + NTFS; exact Tk callbacks with scripted dialogs, no window."""
from pathlib import Path
import os,tempfile,threading,sys,time
from contextlib import closing
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
# 只在临时目录中验证复制与撤销，关闭真实模型和通知。
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(Path(__file__).resolve().parents[1]))
    import server as s
    s.initialize()
    d=base/"synthetic";d.mkdir()
    src=d/"source.txt";src.write_bytes(b"synthetic")
    a=s.PROJECTS.register("alice","project",str(d))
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
            page=browser.new_page();page.add_init_script("if(location.protocol==='http:') localStorage.setItem('eva.activeSession','alice')")
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(url+"/agent")
            def request(data):return page.request.post(url+"/api/agent/file-copy",data={"session":"alice",**data},headers={"Origin":url})
            def offer():
                with page.expect_response("**/api/agent/file-copy") as r:page.click("#file-copy-start")
                receipt=r.value.json()
                assert receipt.get("state")=="await_native",receipt
                return receipt["id"]
            def terminal(task,state):
                out=request(dict(action="status",id=task)).json()
                print("terminal",out,flush=True)
                assert out.get("state")==state,out
                expect(page.locator("#file-copy-start")).to_be_enabled()
            task=offer()
            if "--leave-offer" in sys.argv:
                page.goto("about:blank")
                time.sleep(1)
                result=request(dict(action="status",id=task)).json()
                assert result.get("state")=="cancelled" and result.get("writes")==0,result
                assert list(d.iterdir())==[src] and src.read_bytes()==b"synthetic" and not errors
                print("PASS",browser.version,"native offer cancelled after leave, writes 0")
                browser.close()
                sys.exit(0)
            assert request({"action":"offer"}).status==409
            # Real Tk path receives cancellation, no show/no GUI.
            with patch("tkinter.filedialog.askopenfilename",return_value=""):
                choose_file_dialog(picker,task,None)
            terminal(task,"cancelled")
            task=offer()
            with patch("tkinter.filedialog.askopenfilename",return_value=str(src)),patch("tkinter.simpledialog.askstring",return_value="copy.txt"),patch("tkinter.messagebox.askyesno",return_value=False):
                choose_file_dialog(picker,task,None)
            terminal(task,"cancelled")
            assert not (d/"copy.txt").exists()
            task=offer()
            picker.choose_local(task,src,"copy.txt")
            src.write_bytes(b"changed after native preview")
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("changed source was copied")
            terminal(task,"unverified")
            assert not (d/"copy.txt").exists()
            task=offer()
            # Browser cancellation remains a known terminal state, no double callback rejection.
            page.click("#file-copy-cancel")
            terminal(task,"cancelled")
            # Actual copy publication then deliberately lost receipt; never say cancelled/zero writes.
            task=offer()
            picker.choose_local(task,src,"unknown.txt")
            copying,_=picker.selected[task]
            real_confirm=copying.confirm
            def lost_receipt(*args):
                real_confirm(*args)
                raise OSError("simulated post-publish receipt loss")
            with patch.object(copying,"confirm",side_effect=lost_receipt):
                try:picker.confirm_local(task)
                except OSError:pass
                else:raise AssertionError("receipt loss not propagated")
            terminal(task,"unverified")
            assert "writes" not in request(dict(action="status",id=task)).json()
            assert "writes" not in request(dict(action="cancel",id=task)).json()
            assert (d/"unknown.txt").read_bytes()==src.read_bytes()
            task=offer()
            picker.shutdown()
            terminal(task,"cancelled")
            assert not errors,errors
            print("Edge",browser.version,"local file-cancel, declined preview, changed-source failure, shutdown, immediate reoffer, duplicate pending denied, actual post-publish lost receipt unverified, JS errors=0")
            browser.close()
    finally:
        picker.shutdown();http.shutdown();http.server_close()
