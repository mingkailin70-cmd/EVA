"""R4 simple rectangular Word-table + Excel exact-ref checklist preview/cancel and save."""
from pathlib import Path
import os,sys,tempfile,threading,json,hashlib,zipfile,xml.etree.ElementTree as ET
from contextlib import closing
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def table_doc(path,variant="simple"):
    w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    types='<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    def para(text):return '<w:p><w:r><w:t>'+text+'</w:t></w:r></w:p>'
    def cell(text,extra=""):return '<w:tc>'+extra+para(text)+'</w:tc>'
    grid='<w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="2000"/></w:tblGrid>'
    if variant=="unequal":grid=grid.replace('w:w="2000"/></w:tblGrid>','w:w="1500"/></w:tblGrid>')
    merge='<w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' if variant=="merged" else ""
    nested='<w:tbl>'+grid+'<w:tr>'+cell("嵌套")+cell("不导出")+'</w:tr></w:tbl>' if variant=="nested" else ""
    body='<w:document xmlns:w="'+w+'"><w:body>'+para("合同资料")+'<w:tbl><w:tblPr/>'+grid+'<w:tr>'+cell("字段")+cell("原值")+'</w:tr><w:tr>'+cell("项目条目")+'<w:tc>'+merge+para("采购预算 100元（合同草案）")+nested+'</w:tc></w:tr></w:tbl></w:body></w:document>'
    with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_STORED) as z:
        z.writestr("[Content_Types].xml",types);z.writestr("word/document.xml",body)

with tempfile.TemporaryDirectory(dir=root) as tmp,tempfile.TemporaryDirectory(prefix="eva-report-output-") as output:
    base=Path(tmp);dest=Path(output)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_KB_EXCERPT_DIR=output)
    import server as s,project_documents as docs
    from tests.test_project_kb_xlsx import fixture,GRANT
    s.initialize()
    def unexpected(*args,**kwargs):raise AssertionError("actual model invocation forbidden")
    s.AGENT._planner=unexpected;s.model_port=unexpected;s.infer_step=lambda *_:json.dumps(["project.search_passages"])
    d=base/"synthetic";d.mkdir();word=d/"contract.docx";excel=d/"budget.xlsx"
    table_doc(word)
    fixture(excel,value="采购预算 120元（预算表）",sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData>')
    initial={x.name:sha(x) for x in (word,excel)}
    raw=word.read_bytes();indexed=docs.docx_segments(raw)
    target_segment=("docx_table_1_2_2_1",5,"采购预算 100元（合同草案）")
    assert target_segment in indexed and target_segment not in docs.docx_segments(raw,literal_only=True)
    assert target_segment in docs.docx_segments(raw,literal_only=True,literal_tables=True)
    # New admission boundary only: unsupported regular-looking XML table structures remain excluded from literal export.
    rejected=[]
    for variant in ("merged","nested","unequal"):
        candidate=base/(variant+".docx");table_doc(candidate,variant)
        assert any("采购预算 100元" in text for _,_,text in docs.docx_segments(candidate.read_bytes()))
        assert all("采购预算 100元" not in text for _,_,text in docs.docx_segments(candidate.read_bytes(),literal_only=True,literal_tables=True))
        rejected.append(variant)
    project=s.PROJECTS.register("alice","Synthetic table",str(d),xlsx_grant=GRANT);s.PROJECTS.select("alice",project)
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
            page=context.new_page();page.add_init_script("if(location.protocol==='http:') localStorage.setItem('eva.activeSession','alice')")
            page.set_default_timeout(7000);errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+"/agent");expect(page.locator("#project-picker option")).to_have_count(1)
            panel=page.locator("#outline-action");out=page.locator("#outline-list")
            def submit(label):
                with page.expect_response(lambda r:r.url.endswith("/project-preview")) as response:out.get_by_role("button",name=label).click()
                return response.value
            def preview_task(split=False):
                page.fill("#outline-question","采购预算");page.click("#outline-start")
                panel.locator("input").fill("合同草案" if split else "采购预算");panel.get_by_role("button",name="核对本步范围").click()
                with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                    panel.get_by_role("button",name="同意仅本次读取").click()
                assert response.value.ok,response.value.text();body=response.value.json();data=body["observations"][0]["data"]
                if split:
                    assert len(data["items"])==1
                    out.get_by_label("同一项目追加一次检索").fill("预算表")
                    submit("核对第二次读取范围")
                    with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="excerpt_join") as joined:
                        second=submit("同意第二次读取并合并").json()
                    assert joined.value.json()=={"state":"joined","writes":0}
                    assert not list(dest.iterdir())
                    data["items"].extend(second["observations"][0]["data"]["items"])
                    assert data["matchedFiles"]==1
                else:
                    assert data["matchedFiles"]==2
                assert body["writes"]==0 and body.get("excerptOffer") and len(data["items"])==2
                by={x["file"]:x for x in data["items"]};w=by[word.name];x=by[excel.name]
                assert (w["locator"],w["table"],w["row"],w["cell"],w["cellParagraph"],w["number"],w["quote"])==("docx_table_cell_paragraph",1,2,2,1,5,target_segment[2])
                assert (x["locator"],x["sheet"],x["cell"],x["quote"])==("xlsx_cell",GRANT["sheet"],"A1","采购预算 120元（预算表）")
                assert all(i["content_sha256"]==initial[name] for name,i in by.items())
                assert not data.get("conflicts")
                if not split:
                    review, = data["comparison"]["amountReviews"]
                    assert {e["ref"]:e["amount"] for e in review["entries"]} == {w["ref"]:"100", x["ref"]:"120"}
                    expect(out).to_contain_text("采购预算金额不同")
                    for e in review["entries"]:
                        out.get_by_role("button",name=e["amount"]+review["unit"]+" ·").click()
                        expect(out.locator("p:focus")).to_contain_text(e["ref"])
                    assert not list(dest.iterdir())
                checks=out.locator("fieldset input[type=checkbox]");expect(checks).to_have_count(2)
                for check in checks.all():check.check()
                out.locator("fieldset select").select_option("checklist")
                out.locator("fieldset textarea").nth(0).fill("采购预算表格核查")
                out.locator("fieldset textarea").nth(1).fill("金额口径待人工核实")
                preview=submit("预览 DOCX 保存范围")
                assert preview.ok and preview.json()["writes"]==0 and not list(dest.iterdir()),preview.text()
                refs={i["ref"] for i in data["items"]};assert set(preview.request.post_data_json["refs"])==refs
                section=out.locator("fieldset section");expect(section).to_contain_text("表格 1 XML行 2 XML单元格 2 格内段落 1")
                expect(section).to_contain_text("预算 · A1 · text")
                amounts, = preview.json()["amountReviews"]
                assert {e["ref"]:e["amount"] for e in amounts["entries"]} == {w["ref"]:"100", x["ref"]:"120"}
                expect(section).to_contain_text("采购预算金额不同")
                expect(section).to_contain_text("仅预览提示")
                for e in amounts["entries"]:
                    section.get_by_role("button",name=e["amount"]+amounts["unit"]+" ·").click()
                    expect(section.locator("li:focus")).to_contain_text(e["ref"])
                assert not list(dest.iterdir())
                for i in data["items"]:
                    expect(section).to_contain_text(i["ref"]);expect(section).to_contain_text(i["quote"])
                return preview,data
            if "--leave-preview" in sys.argv:
                import time
                preview,_=preview_task(split=True)
                with s.EXCERPTS.lock:
                    jobs=list(s.EXCERPTS.jobs.values())
                assert any(job.state=="preview" for job in jobs)
                payload=dict(session="alice",action="excerpt_confirm",
                             offer=preview.request.post_data_json["offer"],token=preview.json()["token"])
                page.goto("about:blank")
                # 不发状态查询，让页面撤销独立释放文件锁。
                deadline=time.monotonic()+3
                while any(job.state!="closed" for job in jobs) and time.monotonic()<deadline:
                    time.sleep(.05)
                assert all(job.state=="closed" for job in jobs)
                replay=page.request.post(origin+"/api/agent/project-preview",headers={"Origin":origin},data=payload)
                assert replay.status==409 and not list(dest.iterdir())
                assert not errors and not blocked and initial=={x.name:sha(x) for x in (word,excel)}, (errors,blocked)
                print("PASS",browser.version,"joined preview closed on leave, replay 409, writes 0")
                browser.close()
                sys.exit(0)
            first,data1=preview_task();cancel=submit("放弃摘录");assert cancel.status==200 and not list(dest.iterdir())
            def api(action,session="alice",**args):
                return page.request.post(origin+"/api/agent/project-preview",headers={"Origin":origin},
                                         data=dict(session=session,action=action,**args))
            def read(question):
                prepared=api("prepare_kb",question=question).json()
                readback=api("confirm",requestId=prepared["requestId"]).json()
                return readback["excerptOffer"], readback["observations"][0]["data"]["items"]
            one,items=read("采购预算")
            two,more=read("合同草案")
            assert more[0]["ref"] in {v["ref"] for v in items}
            pair=dict(offer=one,secondOffer=two)
            assert api("excerpt_join",session="bob",**pair).status==409
            assert api("excerpt_join",**pair).status==200
            assert api("excerpt_join",**pair).status==409
            refs=[v["ref"] for v in items]
            assert api("excerpt_preview",offer=two,refs=refs).status==409
            pending=api("excerpt_preview",offer=one,refs=refs).json()
            assert api("excerpt_cancel",offer=two).status==200
            assert api("excerpt_confirm",offer=one,token=pending["token"]).status==409
            one,_=read("合同草案")
            two,_=read("预算表")
            other=base/"other";other.mkdir();(other/"file.txt").write_text("synthetic")
            other_id=s.PROJECTS.register("alice","Other",str(other))
            s.PROJECTS.select("alice",other_id);s.PROJECTS.select("alice",project)
            assert api("excerpt_join",offer=one,secondOffer=two).status==409
            for key in (one,two):api("excerpt_cancel",offer=key)
            assert not list(dest.iterdir())
            # 合并后仅撤销主票，别名不能再发第二次取消。
            joined,_=preview_task(split=True)
            primary=joined.request.post_data_json["offer"]
            cancellations=[]
            def track_cancel(req):
                if req.method=="POST" and req.url.endswith("/project-preview"):
                    data=req.post_data_json
                    if data.get("action")=="excerpt_cancel":
                        cancellations.append(data["offer"])
            page.on("request",track_cancel)
            assert submit("放弃摘录").status==200
            assert api("excerpt_confirm",offer=primary,token=joined.json()["token"]).status==409
            assert api("excerpt_cancel",offer=primary).status==409
            assert not list(dest.iterdir())
            second,data2=preview_task(split=True);assert {x["ref"] for x in data1["items"]}=={x["ref"] for x in data2["items"]}
            assert cancellations==[primary], cancellations
            saved=submit("确认保存一次 DOCX 副本")
            assert saved.status==200 and saved.json()["state"]=="saved" and saved.json()["writes"]==1,saved.text()
            expect(out).to_contain_text("已保存并回读")
            page.click("#outline-start")
            expect(panel.locator("input")).to_be_visible()
            assert cancellations==[primary], "已保存的副本不应再次撤销"
            target=dest/saved.json()["filename"];assert list(dest.iterdir())==[target] and sha(target)==saved.json()["sha256"]
            with zipfile.ZipFile(target) as z:
                tree=ET.fromstring(z.read("word/document.xml"));paras=["".join(x.itertext()) for x in tree.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p")]
            assert any("contract.docx 表格 1 XML行 2 XML单元格 2 格内段落 1 正文全局段落 5" in x for x in paras)
            assert any("budget.xlsx 工作表 预算 单元格 A1" in x for x in paras)
            for item in data2["items"]:
                assert item["quote"] in paras and "引用："+item["ref"] in paras and "文件 SHA-256："+item["content_sha256"] in paras
            assert "资料核查主题（用户录入）：采购预算表格核查" in paras
            assert "待补/待核项（用户录入，未核实）：金额口径待人工核实" in paras
            assert len([x for x in paras if x.startswith("来源位置：")])==2
            assert {x.name:sha(x) for x in (word,excel)}==initial and not blocked and not errors
            print(json.dumps({"twoQueries":True,"crossOwnerDenied":True,"stalePairDenied":True,"cancelSecondDeniedSave":True,"browser":browser.version,"headless":True,
              "modelCalls":0,"legacyLiteralDirectOnlyPreserved":True,"unsupportedTableLiteralExclusion":rejected,
              "items":data2["items"],"previewHttp":first.status,"cancelHttp":cancel.status,"cancelOutputFiles":0,"secondPreviewHttp":second.status,"saveHttp":saved.status,
              "outputFiles":len(list(dest.iterdir())),"outputSha256":sha(target),"readbackParagraphs":paras,
              "sourceShaUnchanged":True,"externalRequests":len(blocked),"jsErrors":len(errors)},ensure_ascii=True,indent=2))
            browser.close()
    finally:
        http.shutdown();http.server_close()
        with s.EXCERPTS.lock:jobs=list(s.EXCERPTS.jobs.values())
        for job in jobs:job.cancel()
        s.GOAL_HOST.bind_project("alice",None)
