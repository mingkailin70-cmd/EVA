"""Actual hidden Edge/SQLite/NTFS; registered root local-only filename picker and copy."""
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
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_FILE_FIND="1",EVA_FILE_RENAME="0")
    import server as s
    s.initialize()
    d=base/"registered";d.mkdir();nested=d/"nested";nested.mkdir()
    outside=base/"other";outside.mkdir()
    source=d/"budget-final.txt";source.write_text("Synthetic final budget: 120.",encoding="utf8")
    other=d/"budget-draft.txt";other.write_text("Synthetic draft budget: 100.",encoding="utf8")
    (outside/"budget-outside.txt").write_text("Synthetic outside.",encoding="utf8")
    (nested/"budget-nested.txt").write_text("Synthetic nested.",encoding="utf8")
    (d/"unrelated.txt").write_text("Unrelated.",encoding="utf8")
    (d/"budget-unsupported.bin").write_bytes(b"ordinary synthetic bytes")
    source_id,source_data=read_pinned(d,source.name);digest=hashlib.sha256(source_data).hexdigest()
    original_files={x.name:x.read_bytes() for x in d.iterdir() if x.is_file()}
    key=s.PROJECTS.register("alice","synthetic budgets",str(d));s.PROJECTS.select("alice",key)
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
                out=r.value.json();assert out["state"]=="await_native" and out["writes"]==0 and set(out)=={"id","state","writes"}
                return out["id"]
            def local(task,name,approve):
                target=d/name;choices=[];questions=iter(["BuDgEt",name])
                def ask_choice(title,text,**kw):
                    assert "1：budget-draft.txt" in text and "2：budget-final.txt" in text and kw["maxvalue"]==2
                    assert all(x not in text for x in ("budget-outside.txt","budget-nested.txt","budget-unsupported.bin","unrelated.txt","120.","100."))
                    assert not target.exists()
                    choices.append(text);return 2
                def confirm(title,text,**kw):
                    assert source.name in text and target.name in text and digest in text and not target.exists()
                    return approve
                with patch("tkinter.filedialog.askopenfilename") as browse,patch("tkinter.simpledialog.askstring",side_effect=lambda *a,**kw:next(questions)),patch("tkinter.simpledialog.askinteger",side_effect=ask_choice),patch("tkinter.messagebox.askyesno",side_effect=confirm),patch("tkinter.messagebox.showinfo") as done,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    browse.assert_not_called();warning.assert_not_called();assert len(choices)==1 and done.call_count==int(approve)
                return target
            def terminal(task,state,writes):
                expect(page.locator("#file-copy-start")).to_be_enabled()
                out=request(dict(action="status",id=task)).json()
                assert out["state"]==state and out["writes"]==writes,out
                assert "budget-" not in json.dumps(out) and "BuDgEt" not in json.dumps(out)
                return out
            t=offer()
            with patch.dict(os.environ,{"EVA_FILE_FIND":""}):
                try:picker.find_files_local(t,"budget")
                except PermissionError:pass
                else:raise AssertionError("default-off")
            # Metadata-only local lookup; no reading body via copy adapter before choice.
            with patch("file_copy_port.read_pinned",side_effect=AssertionError("content read during metadata lookup")):
                listed_root,matches=picker.find_files_local(t,"BuDgEt")
            assert listed_root==d and [x["name"] for x in matches]==["budget-draft.txt","budget-final.txt"]
            cancelled=local(t,"declined-copy.txt",False)
            assert terminal(t,"cancelled",0)["writes"]==0 and not cancelled.exists()
            t=offer();target=local(t,"review-copy.txt",True)
            out=terminal(t,"copied",1)
            assert out["sha256"]==digest and target.read_bytes()==source_data and read_pinned(d,source.name)==(source_id,source_data)
            assert {x.name:x.read_bytes() for x in d.iterdir() if x.is_file() and x!=target}==original_files
            assert not errors and not picker.file_roots
            print(json.dumps(dict(state="pass",edge=browser.version,metadata_only=True,casefold_query=True,exact_two_candidates=True,unregistered_nested_unsupported_excluded=True,native_full_disk_browse_not_called=True,local_choice_then_separate_confirmation=True,cancel_zero_writes=True,new_copy_one=True,source_unchanged=True,source_sha256=digest,output_sha256=out["sha256"],default_off=True,web_names_and_query_not_returned=True,js_errors=len(errors)),ensure_ascii=True))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
