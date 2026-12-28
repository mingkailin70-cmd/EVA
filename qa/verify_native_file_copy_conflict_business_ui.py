"""Actual hidden Edge + synthetic NTFS + native dialog callbacks; no personal files."""
from pathlib import Path
import hashlib,json,os,sys,tempfile,threading
from contextlib import closing
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
from file_copy_port import read_pinned

with tempfile.TemporaryDirectory(dir=root.parent,prefix="collision-fixture-") as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),
        EVA_ENGINE_ASSETS=str(root),EVA_NO_MODEL="1",EVA_FILE_FIND="0",EVA_FILE_RENAME="0",
        EVA_XLSX_NUMERIC_COPY="0",EVA_XLSX_TEXT_COPY="0",EVA_WORD_OPENXML_APPEND_COPY="0",EVA_PPTX_TEXT_COPY="0")
    import server as s
    s.initialize()
    d=base/"registered";d.mkdir()
    source=d/"source.txt";source.write_bytes(b"synthetic original")
    (d/"COPY.txt").write_bytes(b"existing case alias")
    (d/"copy (2).txt").write_bytes(b"existing second candidate")
    assert (d/"copy.txt").exists(), "ordinary case-insensitive NTFS required"
    source_id,source_raw=read_pinned(d,source.name)
    sha=hashlib.sha256(source_raw).hexdigest()
    def snapshot():
        return {p.name:p.read_bytes() for p in d.iterdir()}
    old=snapshot()
    project=s.PROJECTS.register("alice","synthetic copy conflict",str(d));s.PROJECTS.select("alice",project)
    with closing(s.connect()) as db,db: db.execute("insert into memory_access(session) values('alice')")
    def acl(owner):
        with s.GOAL_HOST.lock:
            return None if owner in s.GOAL_HOST.access_pending else s.GOAL_HOST.version(owner)
    picker=NativeFilePicker();s.file_copies=FileCopyRegistry(picker,s.PROJECTS,acl)
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start();url=f"http://127.0.0.1:{s.PORT}"
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",chromium_sandbox=True)
            page=browser.new_page()
            page.route("**/*",lambda route: route.continue_() if route.request.url.startswith(url+"/") else route.abort())
            page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(url+"/agent")
            def offer():
                with page.expect_response("**/api/agent/file-copy") as r:page.click("#file-copy-start")
                out=r.value.json()
                assert out["state"]=="await_native" and out["writes"]==0 and set(out)=={"id","state","writes"},out
                return out["id"]
            def terminal(task,state,writes):
                expect(page.locator("#file-copy-start")).to_be_enabled()
                res=page.request.post(url+"/api/agent/file-copy",data={"session":"alice","action":"status","id":task},headers={"Origin":url})
                out=res.json();assert out["state"]==state and out["writes"]==writes,out
                assert "filename" not in out and "target" not in out and "suggestion" not in out
                return out
            def choice(task,alternative,accept,approve=None,race=False):
                prompts=[];expected=snapshot()
                def confirm(title,message,**kw):
                    prompts.append(message)
                    if len(prompts)==1:
                        assert "copy.txt" in message and alternative in message and "\u672c\u6b65\u4e0d\u5199\u5165" in message
                        assert snapshot()==expected and task not in picker.selected
                        if race:(d/alternative).write_bytes(b"external collision")
                        return accept
                    assert len(prompts)==2 and source.name in message and alternative in message and sha in message
                    assert task in picker.selected and snapshot()==expected and not (d/alternative).exists()
                    return approve
                with patch("tkinter.filedialog.askopenfilename",return_value=str(source)),patch("tkinter.simpledialog.askstring",return_value="copy.txt"),patch("tkinter.messagebox.askyesno",side_effect=confirm),patch("tkinter.messagebox.showinfo") as done,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    assert len(prompts)==(2 if accept and not race else 1)
                    assert done.call_count==int(bool(approve) and not race)
                    assert warning.call_count==int(race)
            t=offer();choice(t,"copy (3).txt",False)
            assert terminal(t,"cancelled",0)["writes"]==0 and snapshot()==old
            t=offer();choice(t,"copy (3).txt",True,False)
            assert terminal(t,"cancelled",0)["writes"]==0 and snapshot()==old
            t=offer();choice(t,"copy (3).txt",True,race=True)
            assert terminal(t,"cancelled",0)["writes"]==0 and snapshot()=={**old,"copy (3).txt":b"external collision"}
            t=offer();choice(t,"copy (4).txt",True,True)
            out=terminal(t,"copied",1)
            expected={**old,"copy (3).txt":b"external collision","copy (4).txt":source_raw}
            assert out["sha256"]==sha and snapshot()==expected and read_pinned(d,source.name)==(source_id,source_raw)
            # Bounded suggestion exhaustion: no preview, no automatic write or unbounded search.
            for i in range(5,12):(d/f"copy ({i}).txt").write_bytes(f"occupied {i}".encode())
            before=snapshot();t=offer()
            with patch("tkinter.filedialog.askopenfilename",return_value=str(source)),patch("tkinter.simpledialog.askstring",return_value="copy.txt"),patch("tkinter.messagebox.askyesno") as confirm,patch("tkinter.messagebox.showinfo") as done,patch("tkinter.messagebox.showwarning") as warning:
                choose_file_dialog(picker,t,None)
                confirm.assert_not_called();done.assert_not_called();warning.assert_called_once()
            assert terminal(t,"cancelled",0)["writes"]==0 and snapshot()==before
            assert not errors and not picker.selected and not list(d.glob(".eva-*.tmp"))
            print(json.dumps(dict(state="pass",edge=browser.version,case_equivalent_existing=True,second_candidate_skipped=True,
              suggestion_decline_zero=True,final_confirmation_decline_zero=True,late_collision_no_retry=True,second_explicit_confirmation=True,
              one_output=True,source_unchanged=True,existing_bytes_unchanged=True,bounded_exhaustion_zero=True,source_sha256=sha,
              output_sha256=out["sha256"],browser_opaque=True,js_errors=len(errors),synthetic_dialog_callbacks=True),ensure_ascii=True))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
