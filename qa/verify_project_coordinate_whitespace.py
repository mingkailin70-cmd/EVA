"""One real hidden workbench coordinate task: whitespace, formula omission and explicit file scope."""
from pathlib import Path
import os,sys,tempfile,threading,json,hashlib
from contextlib import closing
from playwright.sync_api import sync_playwright,expect

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

with tempfile.TemporaryDirectory(dir=root) as tmp,tempfile.TemporaryDirectory(prefix="eva-report-output-") as output:
    base=Path(tmp);dest=Path(output)
    os.environ.update(EVA_DB=str(base/"main.db"),EVA_PROJECT_DB=str(base/"registry.db"),
        EVA_NO_MODEL="1",EVA_ENGINE_ASSETS=str(root),EVA_KB_EXCERPT_DIR=output)
    import server as s
    from tests.test_project_kb_cross_doc import docx
    from tests.test_project_kb_xlsx import fixture,GRANT
    s.initialize()
    def unexpected(*args,**kwargs):raise AssertionError("actual model invocation forbidden")
    s.AGENT._planner=unexpected;s.model_port=unexpected
    s.infer_step=lambda *_:json.dumps(["project.search_passages"])
    d=base/"synthetic";d.mkdir()
    word=d/"contract.docx";excel=d/"budget.xlsx";history=d/"history.docx";receipt=d/"receipt.txt"
    # Only B1 has the target numeric value; coordinate-shaped words are decoys.
    docx(word,"\u5355\u5143\u683c : B1 \u5355\u5143\u683c : C1 \u5355\u5143\u683c : D1")
    fixture(excel,value="LABEL",sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>367</v></c><c r="C1"><f>SUM(B1,1)</f><v>987654</v></c><c r="D1" t="inlineStr"><is><t> </t></is></c></row></sheetData>')
    docx(history,"\u5355\u5143\u683c : B1 UNSELECTED_SENTINEL")
    receipt.write_text("UNSELECTED_RECEIPT",encoding="utf-8")
    initial={p.name:digest(p) for p in (word,excel,history,receipt)}
    project=s.PROJECTS.register("alice","synthetic-subset",str(d),xlsx_grant=GRANT)
    s.PROJECTS.select("alice",project)
    with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    origin=f"http://127.0.0.1:{s.PORT}"
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,
                args=["--disable-background-networking","--disable-component-update","--no-first-run"])
            context=browser.new_context();blocked=[]
            def only_loopback(route):
                if route.request.url.startswith(origin+"/"):route.continue_()
                else:blocked.append(route.request.url.split("?")[0]);route.abort()
            context.route("**/*",only_loopback)
            page=context.new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.set_default_timeout(7000);errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+"/agent");expect(page.locator("#project-picker option")).to_have_count(1)
            panel=page.locator("#outline-action");out=page.locator("#outline-list")
            def choose(query,selected_names):
                page.fill("#outline-question",query);page.click("#outline-start")
                panel.locator("input").fill(query)
                with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="kb_sources") as response:
                    panel.get_by_role("button",name="限定结果文件（仍核验整个登记项目）").click()
                catalog=response.value.json();assert response.value.ok and set(catalog)=={"state","generation","files"}
                assert {x["file"] for x in catalog["files"]}==set(initial)
                assert all(set(x)=={"file","fileId","sha256"} and x["sha256"]==initial[x["file"]] for x in catalog["files"])
                expect(panel.locator("fieldset")).to_contain_text("仍会读取原已批准项目整体")
                for name in selected_names:panel.locator("fieldset label").filter(has_text=name).locator("input").check()
                return catalog
            def prepare():
                with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="prepare_kb") as response:
                    panel.get_by_role("button",name="核对本步范围").click()
                return response.value
            def read(query,selected_names):
                catalog=choose(query,selected_names);res=prepare();assert res.status==200,res.text()
                payload=res.request.post_data_json;selection=payload["sourceSelection"]
                assert selection["generation"]==catalog["generation"]
                selected={x["fileId"]:x["sha256"] for x in selection["files"]}
                assert selected=={x["fileId"]:x["sha256"] for x in catalog["files"] if x["file"] in selected_names}
                expect(panel).to_contain_text("仍会读取整个原已批准登记项目")
                expect(panel).to_contain_text("这不是物理上只读取所选文件")
                with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                    panel.get_by_role("button",name="同意仅本次读取").click()
                assert response.value.status==200,response.value.text()
                body=response.value.json();data=body["observations"][0]["data"]
                assert body["writes"]==0 and {x["file"] for x in data["selectedSources"]}==set(selected_names)
                assert not data["conflicts"]
                assert all(n not in json.dumps(data) for n in initial if n not in selected_names)
                expect(out).to_contain_text("结果仅限所选登记文件")
                return body,data
            body,data=read("\u5355\u5143\u683c : B1",(word.name,excel.name))
            assert data["cellAddress"]=="B1" and data["indexedPassages"]==3,data
            item,=data["items"]
            assert (item["file"],item["sheet"],item["cell"],item["quote"],item["content_sha256"])==(excel.name,GRANT["sheet"],"B1","367",initial[excel.name])
            assert data["matchedPassages"]==1 and data["matchedFiles"]==1
            assert data["xlsxSources"][0]["omittedFormulas"]==1 and data["xlsxSources"][0]["literalCells"]==2
            expect(out).to_contain_text("367")
            expect(out).not_to_contain_text("UNSELECTED_SENTINEL")
            absent_body,absent=read("\u5355\u5143\u683c: C1",(word.name,excel.name))
            assert absent["cellAddress"]=="C1" and absent["items"]==[] and absent["matchedPassages"]==0,absent
            assert absent["xlsxSources"][0]["omittedFormulas"]==1
            assert "excerptOffer" not in absent_body
            encoded=json.dumps(absent)
            assert "987654" not in encoded and "SUM(B1,1)" not in encoded
            expect(out).not_to_contain_text("987654")
            blank_body,blank=read("\u5355\u5143\u683c : D1",(word.name,excel.name))
            assert blank["cellAddress"]=="D1" and blank["items"]==[] and blank["matchedPassages"]==0 and blank["xlsxSources"][0]["literalCells"]==2,blank
            assert "excerptOffer" not in blank_body
            outside_body,outside=read("\u5355\u5143\u683c\u3000\uff1a\u3000\uff42\uff11",(word.name,history.name))
            assert outside["cellAddress"]=="B1" and outside["items"]==[] and outside["matchedPassages"]==0,outside
            assert "xlsxSources" not in outside and "excerptOffer" not in outside_body
            expect(out).not_to_contain_text("367")
            assert not list(dest.iterdir()) and {p.name:digest(p) for p in (word,excel,history,receipt)}==initial
            assert not blocked and not errors,(blocked,errors)
            print(json.dumps({"base":"203be5ed7dbcbff1c3d65f95c7208451cdf54e5c552188766c7531f00d61c914","browser":browser.version,"headless":True,
              "spacedCoordinate":{"cellAddress":data["cellAddress"],"indexedPassages":data["indexedPassages"],"items":data["items"],"selectedSources":data["selectedSources"]},
              "formulaOmitted":{"cellAddress":absent["cellAddress"],"items":absent["items"],"xlsxSources":absent["xlsxSources"]},
              "blankCoordinate":{"cellAddress":blank["cellAddress"],"items":blank["items"],"xlsxSources":blank["xlsxSources"]},
              "outsideScope":{"cellAddress":outside["cellAddress"],"items":outside["items"],"selectedSources":outside["selectedSources"],"hasXlsxSource":"xlsxSources" in outside},
              "outputFiles":len(list(dest.iterdir())),"sourceShaUnchanged":True,"externalRequests":len(blocked),"jsErrors":len(errors),"modelCalls":0},ensure_ascii=True,indent=2))
            browser.close()
    finally:
        http.shutdown();http.server_close()
        with s.EXCERPTS.lock:jobs=list(s.EXCERPTS.jobs.values())
        for job in jobs:job.cancel()
        s.GOAL_HOST.bind_project("alice",None)
