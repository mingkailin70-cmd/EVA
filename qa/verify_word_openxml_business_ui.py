"""Actual hidden Edge/local backend, native picker dialog fixture, real NTFS DOCX."""
from pathlib import Path
import sys,os,tempfile,threading,hashlib,io,zipfile,json,shutil
from contextlib import closing
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from project_documents import DOCX_TYPE,ParseRefused
from word_openxml_append import plain_paragraphs
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
W="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT="http://schemas.openxmlformats.org/package/2006/content-types"
REL="http://schemas.openxmlformats.org/package/2006/relationships"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
def fixture(external=False,active=False):
    body=f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Original</w:t></w:r></w:p><w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>'
    types=f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="{DOCX_TYPE}"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>'
    rel=f'<Relationships xmlns="{REL}"><Relationship Id="r1" Type="{R}officeDocument" Target="word/document.xml"/></Relationships>'
    ext=' TargetMode="External"' if external else ''
    docrel=f'<Relationships xmlns="{REL}"><Relationship Id="s1" Type="{R}styles" Target="styles.xml"{ext}/></Relationships>'
    style=f'<w:styles xmlns:w="{W}"><w:style w:type="paragraph" w:styleId="Normal"><w:rPr><w:i/></w:rPr></w:style></w:styles>'
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for n,b in (('[Content_Types].xml',types),('_rels/.rels',rel),('word/document.xml',body),('word/_rels/document.xml.rels',docrel),('word/styles.xml',style)):z.writestr(n,b)
        if active:z.writestr('word/vbaProject.bin',b'unsafe')
    return out.getvalue()

with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",
        EVA_ENGINE_ASSETS=str(root),EVA_WORD_OPENXML_APPEND_COPY="1")
    import server as s
    s.initialize()
    d=base/"synthetic";d.mkdir()
    source=d/"estimate.docx";raw=fixture();source.write_bytes(raw)
    assert plain_paragraphs(raw)==("Original",)
    source_sha=hashlib.sha256(raw).hexdigest()
    for bad in (fixture(external=True),fixture(active=True)):
        try:plain_paragraphs(bad)
        except ParseRefused:pass
        else:raise AssertionError("unsafe package accepted")
    project=s.PROJECTS.register("alice","synthetic business estimate",str(d));s.PROJECTS.select("alice",project)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    def acl(owner):
        with s.GOAL_HOST.lock:return None if owner in s.GOAL_HOST.access_pending else s.GOAL_HOST.version(owner)
    picker=NativeFilePicker();s.file_copies=FileCopyRegistry(picker,s.PROJECTS,acl)
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start();url=f"http://127.0.0.1:{s.PORT}"
    addition="\u4e1a\u52a1\u8bf4\u660e\uff1a\u9884\u7b97\u9700\u590d\u6838 & <\u5185\u90e8>"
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
                assert addition not in json.dumps(out,ensure_ascii=False) and "Original" not in json.dumps(out)
                return out
            task=offer()
            assert request({"session":"bob","action":"status","id":task}).status==409
            assert request({"action":"offer","path":str(source),"append":addition}).status==409
            assert request({"action":"confirm","id":task,"append":addition,"nonce":"forged"}).status==409
            def dialogs(task,new,approve):
                target=d/new
                asked=[]
                def yesno(title,text,**kwargs):
                    assert not target.exists()
                    asked.append(text)
                    if len(asked)==1:return True
                    assert "Original" in text and addition in text and "OpenXML" in text,text
                    return approve
                with patch("tkinter.filedialog.askopenfilename",return_value=str(source)),patch("tkinter.simpledialog.askstring",side_effect=[new,addition]),patch("tkinter.messagebox.askyesno",side_effect=yesno),patch("tkinter.messagebox.showinfo") as info,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    warning.assert_not_called()
                    assert len(asked)==2
                    assert info.call_count==int(approve)
                return target
            denied=dialogs(task,"declined.docx",False)
            assert not denied.exists() and list(d.iterdir())==[source]
            assert terminal(task,"cancelled")["writes"]==0
            task=offer()
            with patch.dict(os.environ,{"EVA_WORD_OPENXML_APPEND_COPY":""}):
                try:picker.choose_local(task,source,"disabled.docx",append=addition)
                except PermissionError:pass
                else:raise AssertionError("default off not enforced")
            assert not (d/"disabled.docx").exists()
            preview=picker.choose_local(task,source,"stale.docx",append=addition)
            assert preview["original"]=="Original" and preview["append"]==addition and "token" not in preview
            source.write_bytes(raw+b"changed")
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("stale source accepted")
            assert not (d/"stale.docx").exists()
            source.write_bytes(raw)
            terminal(task,"unverified")
            task=offer()
            result=dialogs(task,"estimate-reviewed.docx",True)
            out=terminal(task,"copied");assert out["writes"]==1 and out["sha256"]==hashlib.sha256(result.read_bytes()).hexdigest()
            assert set(out)=={"id","state","sha256","bytes","writes"},out
            assert source.read_bytes()==raw and sorted(p.name for p in d.iterdir())==["estimate-reviewed.docx","estimate.docx"]
            assert plain_paragraphs(result.read_bytes())==("Original",addition)
            with zipfile.ZipFile(source) as a,zipfile.ZipFile(result) as b:
                assert a.namelist()==b.namelist()
                assert all(a.read(n)==b.read(n) for n in a.namelist() if n!="word/document.xml")
                from xml.sax.saxutils import escape
                fragment=(f'<w:p xmlns:w="{W}"><w:r><w:t xml:space="preserve">'+escape(addition)+'</w:t></w:r></w:p>').encode()
                assert b.read("word/document.xml")==a.read("word/document.xml").replace(b"<w:sectPr>",fragment+b"<w:sectPr>")
            assert request(dict(action="cancel",id=task)).status==409
            try:picker.confirm_local(task)
            except PermissionError:pass
            else:raise AssertionError("replay accepted")
            assert not errors
            shutil.copy2(result,root/"word-openxml-business-evidence.docx")
            print(json.dumps(dict(state="pass",edge=browser.version,source_sha256=source_sha,output_sha256=out["sha256"],source_unchanged=True,only_target_xml_append=True,other_parts_and_styles_unchanged=True,local_preview_exact=True,web_raw_hidden=True,cancel_no_write=True,stale_denied=True,replay_denied=True,wrong_owner_path_confirm_denied=True,default_off=True,macros_external_refused=True,one_output=True,js_errors=len(errors)),ensure_ascii=False))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
