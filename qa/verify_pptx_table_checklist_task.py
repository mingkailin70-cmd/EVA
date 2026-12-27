"""R6 candidate: explicitly opted-in PPTX ordinary table + Excel checklist; static OpenXML only."""
from pathlib import Path
import os,sys,tempfile,threading,json,hashlib,zipfile,xml.etree.ElementTree as ET,subprocess
from contextlib import closing
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from tests.test_project_pptx import fixture as pptx_fixture,grant,P,A,R

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def table_book(variant="simple"):
    def cell(value,attr="",rich=False):
        runs='<a:r><a:t>'+value+'</a:t></a:r>'+('<a:r><a:t>extra</a:t></a:r>' if rich else '')
        return '<a:tc'+attr+'><a:txBody><a:bodyPr/><a:lstStyle/><a:p>'+runs+'</a:p></a:txBody><a:tcPr/></a:tc>'
    hidden=' hidden="1"' if variant=="hidden_frame" else ''
    cx='99999999' if variant=="offpage" else '4000000'
    frame='<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="2" name="Budget table"'+hidden+'/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="100000" y="100000"/><a:ext cx="'+cx+'" cy="2000000"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr/><a:tblGrid><a:gridCol w="2000000"/><a:gridCol w="2000000"/></a:tblGrid><a:tr h="1000000">'+cell("字段")+cell("原值")+'</a:tr><a:tr h="1000000">'+cell("项目条目")+cell("采购预算 100元（演示表）",' gridSpan="2"' if variant=="merged" else '',variant=="rich")+'</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
    show="0" if variant=="hidden_slide" else "1"
    slide=f'<p:sld xmlns:p="{P}" xmlns:a="{A}" show="{show}"><p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id="1" name="heading"/></p:nvSpPr><p:txBody><a:p><a:r><a:t>项目资料</a:t></a:r></a:p></p:txBody></p:sp>'+frame+'</p:spTree></p:cSld></p:sld>'
    pres=f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/></p:presentation>'
    return pptx_fixture({"ppt/slides/slide2.xml":slide,"ppt/presentation.xml":pres})

with tempfile.TemporaryDirectory(dir=root) as tmp,tempfile.TemporaryDirectory(prefix="eva-report-output-") as output:
    base=Path(tmp);dest=Path(output)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_KB_EXCERPT_DIR=output,EVA_PPTX_TABLE_KB="1")
    import server as s,project_pptx as pptx
    from tests.test_project_kb_xlsx import fixture,GRANT
    from project_documents import ParseRefused
    s.initialize()
    def unexpected(*args,**kwargs):raise AssertionError("actual model invocation forbidden")
    s.AGENT._planner=unexpected;s.model_port=unexpected;s.infer_step=lambda *_:json.dumps(["project.search_passages"])
    d=base/"synthetic";d.mkdir();pres=d/"report.pptx";excel=d/"budget.xlsx"
    raw=table_book();pres.write_bytes(raw)
    fixture(excel,value="采购预算 120元（预算表）",sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData>')
    initial={x.name:sha(x) for x in (pres,excel)};old_grant=grant(raw);table_grant=dict(old_grant,tables=True)
    assert pptx.read(raw,old_grant)==[("pptx_slide_1_paragraph",1,"项目资料")]
    with patch.dict(os.environ,{"EVA_PPTX_TABLE_KB":"0"}):
        try:pptx.read(raw,table_grant)
        except ParseRefused:default_off=True
        else:raise AssertionError("explicit table grant must still be disabled by default")
    selected_segment=("pptx_slide_1_table_1_2_2_paragraph",5,"采购预算 100元（演示表）")
    assert selected_segment in pptx.read(raw,table_grant)
    excluded=[]
    for variant in ("merged","rich","hidden_frame","offpage","hidden_slide"):
        sample=table_book(variant);g=dict(grant(sample),tables=True)
        if variant=="hidden_slide":
            try:pptx.read(sample,g)
            except ParseRefused:excluded.append(variant)
            else:raise AssertionError("hidden slide read")
        else:
            assert pptx.read(sample,g)==[("pptx_slide_1_paragraph",1,"项目资料")]
            excluded.append(variant)
    # Actual trusted registration CLI: affirmative fixture retyping exact directory, worksheet, and distinct PPTX table suffix.
    registration=subprocess.run([sys.executable,"-B","-X","utf8",str(root/"register_project.py"),"--index",str(base/"registry.db"),"--session","alice","--name","Synthetic PPTX table",
       "--directory",str(d),"--xlsx-file",excel.name,"--xlsx-sheet",GRANT["sheet"],"--pptx-file",pres.name,"--pptx-slide","1","--pptx-sha256",initial[pres.name],"--pptx-table"],
        input=str(d)+"\n"+excel.name+":"+GRANT["sheet"]+"\n"+pres.name+":1:"+initial[pres.name]+":tables\n",encoding="utf-8",capture_output=True,check=True,timeout=15)
    project,=[x["id"] for x in s.PROJECTS.list("alice")["projects"] if x["name"]=="Synthetic PPTX table"]
    assert s.PROJECTS.selected("alice") is None
    with closing(s.PROJECTS.connect(True)) as db:manifest=json.loads(s.PROJECTS._row(db,"alice",project)["manifest"])
    assert manifest["pptx_grant"]==table_grant
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    origin=f"http://127.0.0.1:{s.PORT}";threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,args=["--disable-background-networking","--disable-component-update","--no-first-run"])
            context=browser.new_context();blocked=[]
            def only_loopback(route):
                if route.request.url.startswith(origin+"/"):route.continue_()
                else:blocked.append(route.request.url.split("?")[0]);route.abort()
            context.route("**/*",only_loopback)
            page=context.new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.set_default_timeout(7000);errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+"/agent");expect(page.locator("#project-picker option")).to_have_count(1)
            page.locator("#project-picker").select_option(project)
            with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="list") as settled:
                with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="select") as selected:
                    page.click("#project-select")
                assert selected.value.ok and selected.value.json()["selected"]==project,selected.value.text()
            assert settled.value.ok and settled.value.json()["selected"]==project,settled.value.text()
            expect(page.locator("#project-registry-status")).to_contain_text("Synthetic PPTX table")
            panel=page.locator("#outline-action");out=page.locator("#outline-list")
            page.fill("#outline-question","采购预算");page.click("#outline-start");panel.locator("input").fill("采购预算")
            panel.get_by_role("button",name="核对本步范围").click()
            with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                panel.get_by_role("button",name="同意仅本次读取").click()
            assert response.value.ok,response.value.text();body=response.value.json();data=body["observations"][0]["data"]
            assert body["writes"]==0 and body.get("excerptOffer") and len(data["items"])==2 and data["matchedFiles"]==2
            by={x["file"]:x for x in data["items"]};ppt=by[pres.name];x=by[excel.name]
            assert (ppt["locator"],ppt["slide"],ppt["table"],ppt["row"],ppt["cell"],ppt["number"],ppt["quote"])==("pptx_table_cell_paragraph",1,1,2,2,5,selected_segment[2])
            assert (x["locator"],x["sheet"],x["cell"],x["quote"])==("xlsx_cell",GRANT["sheet"],"A1","采购预算 120元（预算表）")
            assert all(i["content_sha256"]==initial[name] for name,i in by.items()) and not data.get("conflicts") and not data.get("comparison",{}).get("amountReviews")
            checks=out.locator("fieldset input[type=checkbox]");expect(checks).to_have_count(2)
            for check in checks.all():check.check()
            out.locator("fieldset select").select_option("checklist")
            out.locator("fieldset textarea").nth(0).fill("采购预算PPTX表与Excel人工核查")
            pending="演示表100元与预算表120元，金额口径待核，不确认事实冲突。"
            out.locator("fieldset textarea").nth(1).fill(pending)
            def submit(label):
                with page.expect_response(lambda r:r.url.endswith("/project-preview")) as response:out.get_by_role("button",name=label).click()
                return response.value
            preview=submit("预览 DOCX 保存范围")
            assert preview.ok and preview.json()["writes"]==0 and not list(dest.iterdir()),preview.text()
            refs={i["ref"] for i in data["items"]};assert set(preview.request.post_data_json["refs"])==refs
            section=out.locator("fieldset section");expect(section).to_contain_text("幻灯片 1 页 XML表格 1 行 2 单元格 2")
            expect(section).to_contain_text("预算 · A1 · text");expect(section).to_contain_text("用户录入，未核实")
            for i in data["items"]:expect(section).to_contain_text(i["ref"]);expect(section).to_contain_text(i["quote"])
            saved=submit("确认保存一次 DOCX 副本")
            assert saved.status==200 and saved.json()["state"]=="saved" and saved.json()["writes"]==1,saved.text()
            target=dest/saved.json()["filename"];assert list(dest.iterdir())==[target] and sha(target)==saved.json()["sha256"]
            with zipfile.ZipFile(target) as z:
                tree=ET.fromstring(z.read("word/document.xml"));paras=["".join(x.itertext()) for x in tree.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p")]
            assert any("report.pptx 幻灯片 1 XML表格 1 行 2 单元格 2 静态段落 5" in t for t in paras)
            assert any("budget.xlsx 工作表 预算 单元格 A1" in t for t in paras)
            for item in data["items"]:
                assert item["quote"] in paras and "引用："+item["ref"] in paras and "文件 SHA-256："+item["content_sha256"] in paras
            assert "待补/待核项（用户录入，未核实）："+pending in paras
            assert len([t for t in paras if t.startswith("来源位置：")])==2
            assert {f.name:sha(f) for f in (pres,excel)}==initial and not blocked and not errors
            print(json.dumps({"baseline":"joint-e567-R6:A55AE65316001ED64A7891AC76BF803DA14C6C22B05F4940F75F16412098A5EB","browser":browser.version,"headless":True,
               "defaultOff":default_off,"oldGrantBodyOnly":True,"explicitHostCliTableFixtureApproval":True,"grant":table_grant,"unsupportedTableExclusion":excluded,
               "items":data["items"],"automaticFactConflict":False,"previewHttp":preview.status,"saveHttp":saved.status,"outputFiles":len(list(dest.iterdir())),"outputSha256":sha(target),
               "readbackParagraphs":paras,"sourceShaUnchanged":True,"externalRequests":len(blocked),"jsErrors":len(errors),"modelCalls":0},ensure_ascii=True,indent=2))
            browser.close()
    finally:
        http.shutdown();http.server_close()
        with s.EXCERPTS.lock:jobs=list(s.EXCERPTS.jobs.values())
        for job in jobs:job.cancel()
        s.GOAL_HOST.bind_project("alice",None)
