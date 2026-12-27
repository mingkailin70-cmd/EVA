"""真实隐藏 Edge + localhost/SQLite + 合成 NTFS；本机对话授权夹具，不启动 Office。"""
from pathlib import Path
import sys,os,tempfile,threading,hashlib,io,zipfile,json,shutil
from contextlib import closing
from unittest.mock import patch
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from project_documents import ParseRefused
from project_pptx import P,A,REL,CT
from pptx_text_copy import package
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
OLD="预算：100元";NEW="预算：120元 & <待核>"
def fixture(template):
    # Derive an isolated plain two-or-more-slide package from earlier generated
    # synthetic native evidence, never edit that evidence or open Office.
    buf=io.BytesIO()
    with zipfile.ZipFile(template) as z,zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as out:
        for n in z.namelist():
            if n=="docProps/thumbnail.jpeg":continue
            tree=ET.fromstring(z.read(n))
            for el in tree.iter():
                for child in list(el):
                    if child.tag.rsplit("}",1)[-1]=="extLst":el.remove(child)
                    elif n=="_rels/.rels" and child.get("Type","").endswith("/thumbnail"):el.remove(child)
                    elif n=="[Content_Types].xml" and child.get("Extension")=="jpeg":el.remove(child)
            if n=="ppt/slides/slide1.xml":
                shape=tree.find(P+"cSld/"+P+"spTree/"+P+"sp")
                body=shape.find(P+"txBody")
                for para in body.findall(A+"p"):body.remove(para)
                para=ET.SubElement(body,A+"p")
                run=ET.SubElement(para,A+"r")
                ET.SubElement(run,A+"rPr",{"lang":"zh-CN","sz":"1500","b":"1"})
                ET.SubElement(run,A+"t").text=OLD
            out.writestr(n,ET.tostring(tree,encoding="utf-8",xml_declaration=True))
    return buf.getvalue()
template=Path(sys.argv[1]);template_sha=hashlib.sha256(template.read_bytes()).hexdigest()
assert template_sha=="e8c46f25780391d0df6fa76510027f6ef660ce0266daec409d772c1e6497fc25"
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_PPTX_TEXT_COPY="1",EVA_FILE_RENAME="0")
    import server as s
    s.initialize()
    d=base/"synthetic";d.mkdir()
    source=d/"estimate.pptx";raw=fixture(template);source.write_bytes(raw)
    part,index,old=package(raw,1,"2");assert old==OLD
    source_sha=hashlib.sha256(raw).hexdigest()
    project=s.PROJECTS.register("alice","synthetic estimate",str(d),pptx_grant=dict(name=source.name,slide=1,sha256=source_sha));s.PROJECTS.select("alice",project)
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
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(url+"/agent")
            def request(data):return page.request.post(url+"/api/agent/file-copy",data={"session":"alice",**data},headers={"Origin":url})
            def offer():
                with page.expect_response("**/api/agent/file-copy") as response:page.click("#file-copy-start")
                out=response.value.json();assert out["state"]=="await_native" and out["writes"]==0 and set(out)=={"id","state","writes"},out
                return out["id"]
            def terminal(task,state):
                expect(page.locator("#file-copy-start")).to_be_enabled()
                out=request(dict(action="status",id=task)).json()
                assert out["state"]==state,out
                assert OLD not in json.dumps(out,ensure_ascii=False) and NEW not in json.dumps(out,ensure_ascii=False)
                return out
            task=offer()
            assert request({"session":"bob","action":"status","id":task}).status==409
            assert request({"action":"offer","path":str(source),"pptx":["1","2",NEW]}).status==409
            def dialogs(task,new,approve):
                target=d/new;asked=[]
                def yesno(title,text,**kwargs):
                    assert not target.exists()
                    asked.append(text)
                    if len(asked)==1:return True
                    assert OLD in text and NEW in text and "PowerPoint" in text and "1 /" in text and "ID：2" in text,text
                    return approve
                answers=iter([new,"1","2",NEW])
                def ask(title,text,**kwargs):
                    answer=next(answers)
                    if answer=="2":assert "2："+OLD in text and "请选择" in text
                    return answer
                with patch("tkinter.filedialog.askopenfilename",return_value=str(source)),patch("tkinter.simpledialog.askstring",side_effect=ask),patch("tkinter.messagebox.askyesno",side_effect=yesno),patch("tkinter.messagebox.showinfo") as info,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    warning.assert_not_called();assert len(asked)==2 and info.call_count==int(approve)
                return target
            assert not dialogs(task,"declined.pptx",False).exists()
            assert terminal(task,"cancelled")["writes"]==0 and list(d.iterdir())==[source]
            task=offer()
            with patch.dict(os.environ,{"EVA_PPTX_TEXT_COPY":""}):
                try:picker.choose_local(task,source,"disabled.pptx",pptx=("1","2",NEW))
                except PermissionError:pass
                else:raise AssertionError("default off not enforced")
            result=dialogs(task,"estimate-reviewed.pptx",True)
            out=terminal(task,"copied");assert out["writes"]==1 and out["sha256"]==hashlib.sha256(result.read_bytes()).hexdigest()
            assert set(out)=={"id","state","sha256","bytes","writes"},out
            assert source.read_bytes()==raw and sorted(p.name for p in d.iterdir())==["estimate-reviewed.pptx","estimate.pptx"]
            assert package(result.read_bytes(),1,"2")== (part,index,NEW)
            with zipfile.ZipFile(source) as a,zipfile.ZipFile(result) as b:
                assert a.namelist()==b.namelist()
                assert all(a.read(n)==b.read(n) for n in a.namelist() if n!=part)
                assert a.read(part).count(OLD.encode())==1
                assert b.read(part)==a.read(part).replace(OLD.encode(),escape(NEW).encode())
            assert request(dict(action="cancel",id=task)).status==409
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("replay")
            assert not errors and hashlib.sha256(template.read_bytes()).hexdigest()==template_sha
            shutil.copy2(source,root/"pptx-text-source.pptx");shutil.copy2(result,root/"pptx-text-result.pptx")
            print(json.dumps(dict(state="pass",edge=browser.version,template_sha256=template_sha,source_sha256=source_sha,output_sha256=out["sha256"],slide=1,shape="2",old=OLD,new=NEW,source_unchanged=True,only_target_text_bytes=True,other_parts_styles_unchanged=True,local_preview_exact=True,local_supported_shape_choice=True,web_raw_hidden=True,cancel_no_write=True,replay_denied=True,wrong_owner_path_denied=True,default_off=True,one_output=True,js_errors=len(errors)),ensure_ascii=False))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
