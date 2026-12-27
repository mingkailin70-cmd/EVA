"""Actual hidden Edge/SQLite/NTFS simple shared-string edit, independent synthetic source."""
from pathlib import Path
import sys,os,tempfile,threading,json,hashlib,io,zipfile
from contextlib import closing
from unittest.mock import patch
from xml.sax.saxutils import escape
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root));sys.path.insert(0,str(root/"tests"))
from test_xlsx_numeric_copy import fixture,M
from file_copy_picker import NativeFilePicker,choose_file_dialog
from file_copy_registry import FileCopyRegistry
from file_copy_port import read_pinned
from xlsx_numeric_copy import value,numeric_copy,shared_info,SHARED
from project_documents import ParseRefused,xml
import project_xlsx as x
OLD="待审核";EXISTING="已核";NEW="预算待核 & <部门>"
PART="xl/worksheets/sheet1.xml"
g={"name":"budget.xlsx","sheet":"Budget"}
def workbook(raw,count="3",unique="2",rich=False):
    out=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as a,zipfile.ZipFile(out,"w") as b:
        for n in a.namelist():
            data=a.read(n)
            if n==PART:
                data=f'<worksheet xmlns="{M}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c><c r="D1" s="0"><v>12.5</v></c></row></sheetData></worksheet>'.encode()
            if n=="[Content_Types].xml":data=data.replace(b"</Types>",f'<Override PartName="/xl/sharedStrings.xml" ContentType="{x.TYPES[SHARED]}"/></Types>'.encode())
            if n=="xl/_rels/workbook.xml.rels":data=data.replace(b"</Relationships>",f'<Relationship Id="r3" Type="{x.OFFICE_R}sharedStrings" Target="sharedStrings.xml"/></Relationships>'.encode())
            b.writestr(n,data)
        before=f'<r><t>{OLD}</t></r>' if rich else f'<t>{OLD}</t>'
        b.writestr(SHARED,f'<sst xmlns="{M}" count="{count}" uniqueCount="{unique}"><si>{before}</si><si><t>{EXISTING}</t></si></sst>')
    return out.getvalue()
raw=workbook(fixture())
assert value(raw,g,"A1",text=True)[1]==OLD
# Narrow alternative: reuse an already present equivalent old plain entry, no shared table write.
reused=numeric_copy(raw,g,"A1",OLD,EXISTING,text=True)
with zipfile.ZipFile(io.BytesIO(raw)) as a,zipfile.ZipFile(io.BytesIO(reused)) as b:
    assert a.read(SHARED)==b.read(SHARED)
    assert b.read(PART)==a.read(PART).replace(b'<c r="A1" t="s"><v>0</v>',b'<c r="A1" t="s"><v>1</v>')
for bad,cell in [(raw,"C1"),(workbook(fixture(),count="4"),"A1"),(workbook(fixture(),unique="3"),"A1"),(workbook(fixture(),rich=True),"A1")]:
    try:value(bad,g,cell,text=True)
    except ParseRefused:pass
    else:raise AssertionError("unsupported shared table accepted")
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_XLSX_TEXT_COPY="1",EVA_XLSX_NUMERIC_COPY="0",EVA_FILE_RENAME="0",EVA_FILE_FIND="0")
    import server as s
    s.initialize()
    d=base/"synthetic";d.mkdir();source=d/"budget.xlsx";source.write_bytes(raw)
    sid,data=read_pinned(d,source.name);digest=hashlib.sha256(data).hexdigest()
    key=s.PROJECTS.register("alice","synthetic shared workbook",str(d),xlsx_grant=g);s.PROJECTS.select("alice",key)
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
            def terminal(task,state,writes):
                expect(page.locator("#file-copy-start")).to_be_enabled()
                out=request(dict(action="status",id=task)).json()
                assert out["state"]==state and out["writes"]==writes,out
                assert OLD not in json.dumps(out,ensure_ascii=False) and NEW not in json.dumps(out,ensure_ascii=False)
                return out
            def dialogs(task,name,approve):
                target=d/name;viewed=[]
                def yes(title,text,**kw):
                    assert not target.exists()
                    viewed.append(text)
                    if len(viewed)==1:
                        assert "共享字符串" in text and "其他格引用" in text
                        return True
                    assert "Budget / A1" in text and OLD in text and NEW in text and digest in text and "不改变文本单元格类型" in text
                    return approve
                with patch("tkinter.filedialog.askopenfilename",return_value=str(source)),patch("tkinter.simpledialog.askstring",side_effect=[name,"Budget","A1",NEW]),patch("tkinter.messagebox.askyesno",side_effect=yes),patch("tkinter.messagebox.showinfo") as done,patch("tkinter.messagebox.showwarning") as warning:
                    choose_file_dialog(picker,task,None)
                    warning.assert_not_called();assert len(viewed)==2 and done.call_count==int(approve)
                return target
            task=offer()
            with patch.dict(os.environ,{"EVA_XLSX_TEXT_COPY":""}):
                try:picker.choose_local(task,source,"disabled.xlsx",xlsx_text=("Budget","A1",NEW))
                except PermissionError:pass
                else:raise AssertionError("default-off")
            assert not dialogs(task,"declined.xlsx",False).exists();terminal(task,"cancelled",0)
            task=offer();target=dialogs(task,"budget-reviewed.xlsx",True)
            out=terminal(task,"copied",1)
            assert read_pinned(d,source.name)==(sid,raw) and len(list(d.iterdir()))==2
            assert out["sha256"]==hashlib.sha256(target.read_bytes()).hexdigest()
            parsed=x.read(target.read_bytes(),{"name":target.name,"sheet":"Budget"})
            assert [(c["cell"],c["valueType"],c["quote"]) for c in parsed["cells"]]==[("A1","text",NEW),("B1","text",OLD),("C1","text",EXISTING),("D1","number_raw","12.5")]
            assert parsed["omittedFormulas"]==0
            with zipfile.ZipFile(source) as a,zipfile.ZipFile(target) as b:
                assert a.namelist()==b.namelist() and all(a.read(n)==b.read(n) for n in a.namelist() if n not in (PART,SHARED))
                assert b.read(PART)==a.read(PART).replace(b'<c r="A1" t="s"><v>0</v>',b'<c r="A1" t="s"><v>2</v>')
                item=(f'<si xmlns="{M}"><t>'+escape(NEW)+'</t></si>').encode()
                assert b.read(SHARED)==a.read(SHARED).replace(b'uniqueCount="2"',b'uniqueCount="3"').replace(b"</sst>",item+b"</sst>")
                assert shared_info(b,xml(b.read(PART)))==([OLD,EXISTING,NEW],{"A1":2,"B1":0,"C1":1})
            assert not errors
            (root/"xlsx-shared-source.xlsx").write_bytes(raw);(root/"xlsx-shared-output.xlsx").write_bytes(target.read_bytes())
            print(json.dumps(dict(state="pass",edge=browser.version,selected_sheet="Budget",cell="A1",source_sha256=digest,output_sha256=out["sha256"],source_identity_bytes_unchanged=True,others_and_styles_unchanged=True,cell_type="s",old_shared_entry_bytes_unchanged=True,other_old_reference_preserved="B1",count_before=3,count_after=3,unique_before=2,unique_after=3,new_index=2,reuse_existing_static_pass=True,singleton_counts_rich_denied=True,formulas=0,cancel_zero=True,new_copy_one=True,local_preview_and_confirmation=True,default_off=True,web_text_not_returned=True,js_errors=len(errors)),ensure_ascii=True))
            browser.close()
    finally:
        picker.shutdown();s.GOAL_HOST.bind_project("alice",None);http.shutdown();http.server_close()
