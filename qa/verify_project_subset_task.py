"""One real hidden workbench task: explicitly limit evidence to selected registered files."""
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
    docx(word,"采购预算 100元（合同草案）")
    fixture(excel,value="采购预算 120元（预算表）",sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData>')
    docx(history,"采购预算 999元（预算表）")
    receipt.write_text("采购预算 付款确认 仅历史记录",encoding="utf-8")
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
            def choose(query):
                page.fill("#outline-question",query);page.click("#outline-start")
                panel.locator("input").fill(query)
                with page.expect_response(lambda r:r.url.endswith("/api/projects") and r.request.post_data_json.get("action")=="kb_sources") as response:
                    panel.get_by_role("button",name="限定结果文件（仍核验整个登记项目）").click()
                catalog=response.value.json();assert response.value.ok and set(catalog)=={"state","generation","files"}
                assert {x["file"] for x in catalog["files"]}==set(initial)
                assert all(set(x)=={"file","fileId","sha256"} and x["sha256"]==initial[x["file"]] for x in catalog["files"])
                expect(panel.locator("fieldset")).to_contain_text("仍会读取原已批准项目整体")
                for name in (word.name,excel.name):panel.locator("fieldset label").filter(has_text=name).locator("input").check()
                return catalog
            def prepare():
                with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="prepare_kb") as response:
                    panel.get_by_role("button",name="核对本步范围").click()
                return response.value
            def read(query):
                catalog=choose(query);res=prepare();assert res.status==200,res.text()
                payload=res.request.post_data_json;selection=payload["sourceSelection"]
                assert selection["generation"]==catalog["generation"]
                selected={x["fileId"]:x["sha256"] for x in selection["files"]}
                assert selected=={x["fileId"]:x["sha256"] for x in catalog["files"] if x["file"] in (word.name,excel.name)}
                expect(panel).to_contain_text("仍会读取整个原已批准登记项目")
                expect(panel).to_contain_text("这不是物理上只读取所选文件")
                with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                    panel.get_by_role("button",name="同意仅本次读取").click()
                assert response.value.status==200,response.value.text()
                body=response.value.json();data=body["observations"][0]["data"]
                assert body["writes"]==0 and {x["file"] for x in data["selectedSources"]}=={word.name,excel.name}
                assert data["indexedPassages"]==2 and not data["conflicts"]
                assert history.name not in json.dumps(data) and receipt.name not in json.dumps(data)
                expect(out).to_contain_text("结果仅限所选登记文件")
                return body,data
            missing_body,missing=read("采购预算 付款确认")
            assert missing["matchedPassages"]==0 and missing["items"]==[]
            assert missing["coverage"]["state"]=="incomplete" and missing["coverage"]["missingTerms"]==["付款确认"]
            assert "excerptOffer" not in missing_body and all(x["file"] in (word.name,excel.name) for x in missing["coverage"]["partialEvidence"]["items"])
            expect(out).to_contain_text("所选文件未匹配词项：付款确认")
            expect(out).to_contain_text("不支持完整结论")
            body,data=read("采购预算")
            assert data["matchedFiles"]==2 and data["matchedPassages"]==2 and body.get("excerptOffer")
            assert {x["file"] for x in data["items"]}=={word.name,excel.name}
            for item in data["items"]:assert item["content_sha256"]==initial[item["file"]]
            review,=data["comparison"]["amountReviews"]
            assert {x["amount"] for x in review["entries"]}=={"100","120"} and review["status"]=="needs_review"
            assert {x["ref"] for x in review["entries"]}=={x["ref"] for x in data["items"]}
            expect(out).to_contain_text("金额不同，请核对期间和口径")
            expect(out).not_to_contain_text("999元")
            checks=out.locator("fieldset input[type=checkbox]");expect(checks).to_have_count(2)
            for check in checks.all():check.check()
            out.locator("fieldset select").select_option("checklist")
            out.locator("fieldset textarea").nth(0).fill("采购预算核查")
            out.locator("fieldset textarea").nth(1).fill("付款确认待核")
            def submit(label):
                with page.expect_response("**/api/agent/project-preview") as response:out.get_by_role("button",name=label).click()
                return response.value
            preview=submit("预览 DOCX 保存范围")
            assert preview.status==200 and preview.json()["writes"]==0 and not list(dest.iterdir()),preview.text()
            assert set(preview.request.post_data_json["refs"])=={x["ref"] for x in data["items"]}
            report=out.locator("fieldset section")
            expect(report).to_contain_text("付款确认待核")
            for item in data["items"]:expect(report).to_contain_text(item["ref"])
            expect(report).not_to_contain_text("999元");expect(report).not_to_contain_text(receipt.name)
            cancel=submit("放弃摘录");assert cancel.status==200 and not list(dest.iterdir())
            # A genuine new registry generation, with source bytes unchanged, invalidates the old selection.
            old=choose("采购预算")
            s.PROJECTS.refresh("alice",project)
            assert s.PROJECTS.source_catalog("alice")[1]!=old["generation"]
            stale=prepare();assert stale.status==409,stale.text()
            assert not list(dest.iterdir()) and {p.name:digest(p) for p in (word,excel,history,receipt)}==initial
            assert not blocked and not errors,(blocked,errors)
            print(json.dumps({"baseline":"joint-e567-R2:87B4C7164CD8A7EEF12495C058663F421989E3B72C598258055DD9FB20CEABE1",
             "browser":browser.version,"headless":True,"modelCalls":0,"originalRegisteredFiles":list(initial),
             "scopeNote":"whole originally approved project is reread for integrity; matching restricted to chosen files",
             "selectedSources":data["selectedSources"],"matchedFiles":data["matchedFiles"],"selectedIndexedPassages":data["indexedPassages"],
             "items":[{k:x[k] for k in ("file","file_id","locator","number","quote","ref","content_sha256")}|({"sheet":x["sheet"],"cell":x["cell"]} if "cell" in x else {}) for x in data["items"]],
             "amountReview":review,"insufficient":{"missingTerms":missing["coverage"]["missingTerms"],"partialRefs":[x["ref"] for x in missing["coverage"]["partialEvidence"]["items"]]},
             "historical999AndReceiptExcluded":True,"previewHttp":preview.status,"cancelHttp":cancel.status,"staleGenerationHttp":stale.status,
             "outputFiles":len(list(dest.iterdir())),"sourceShaUnchanged":True,"externalRequests":len(blocked),"jsErrors":len(errors)},ensure_ascii=True,indent=2))
            browser.close()
    finally:
        http.shutdown();http.server_close()
        with s.EXCERPTS.lock:jobs=list(s.EXCERPTS.jobs.values())
        for job in jobs:job.cancel()
        s.GOAL_HOST.bind_project("alice",None)
