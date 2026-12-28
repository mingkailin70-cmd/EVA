"""Coordinate UI notice: actual approved index read and scoped empty notice."""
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
    docx(word,"scope notice sample")
    fixture(excel,value="budget",sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>367</v></c></row></sheetData>')
    docx(history,"separate scope sample")
    receipt.write_text("scope receipt",encoding="utf-8")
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
            hint="\u5982\u67e5 Excel \u6307\u5b9a\u4f4d\u7f6e\uff0c\u8f93\u5165\u201c\u5355\u5143\u683c:B1\u201d"
            exact="\u5355\u5143\u683c:B1"
            expect(page.locator("small").filter(has_text=hint)).to_be_visible()
            page.fill("#kb-query",exact)
            page.click("#kb-search")
            expect(page.locator("#project-status")).to_contain_text("\u6709\u754c\u672c\u5730\u7d22\u5f15\u539f\u6587\uff08\u542b\u660e\u786e\u83b7\u51c6\u5de5\u4f5c\u8868\u7684\u5b57\u9762\u5355\u5143\u683c\uff09")
            with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                page.click("#project-confirm")
            assert response.value.status==200,response.value.text()
            first=response.value.json()
            initial_read=first["observations"][0]["data"]
            assert first["writes"]==0 and initial_read["cellAddress"]=="B1" and initial_read["items"][0]["quote"]=="367"
            box=page.locator("#project-results")
            expect(box).to_contain_text("\u672c\u6b21\u5355\u5143\u683c\u5750\u6807\u68c0\u7d22")
            expect(box).to_contain_text("\u5355\u5143\u683c B1\uff1a\u4ec5\u5339\u914d\u672c\u6b21\u7ed3\u679c\u8303\u56f4\u5185\u83b7\u51c6\u5de5\u4f5c\u8868\u7684\u5b57\u9762\u7d22\u5f15")
            expect(box).not_to_contain_text("\u8bcd\u6cd5 AND \u5339\u914d")
            first_text=box.inner_text()
            query="\u5355\u5143\u683c:B9"
            page.fill("#outline-question",query);page.click("#outline-start")
            expect(panel).to_contain_text("空白格或公式格没有可用字面索引值")
            expect(panel).to_contain_text("不退回正文检索")
            panel.locator("input").fill(query)
            expect(panel).to_contain_text(hint)
            panel.get_by_role("button",name="\u9650\u5b9a\u7ed3\u679c\u6587\u4ef6\uff08\u4ecd\u6838\u9a8c\u6574\u4e2a\u767b\u8bb0\u9879\u76ee\uff09").click()
            for name in (word.name,excel.name):
                panel.locator("fieldset label").filter(has_text=name).locator("input").check()
            expect(panel).to_contain_text("\u4ecd\u4f1a\u8bfb\u53d6\u539f\u5df2\u6279\u51c6\u9879\u76ee\u6574\u4f53\u8fdb\u884c\u7248\u672c\u4e00\u81f4\u6027\u6821\u9a8c")
            with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="prepare_kb") as response:
                panel.get_by_role("button",name="\u6838\u5bf9\u672c\u6b65\u8303\u56f4").click()
            ticket=response.value.json();assert response.value.ok and ticket["state"]=="await_consent"
            expect(panel).to_contain_text("\u672c\u6b21\u7ed3\u679c\u4ec5\u9650\u6240\u9009\u767b\u8bb0\u6587\u4ef6")
            expect(panel).to_contain_text("\u8fd9\u4e0d\u662f\u7269\u7406\u4e0a\u53ea\u8bfb\u53d6\u6240\u9009\u6587\u4ef6")
            with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                panel.get_by_role("button",name="\u540c\u610f\u4ec5\u672c\u6b21\u8bfb\u53d6").click()
            body=response.value.json();data=body["observations"][0]["data"]
            assert response.value.status==200 and body["writes"]==0 and data["cellAddress"]=="B9" and not data["items"]
            expect(out).to_contain_text("\u5355\u5143\u683c B9\uff1a\u4ec5\u5339\u914d\u672c\u6b21\u7ed3\u679c\u8303\u56f4\u5185\u83b7\u51c6\u5de5\u4f5c\u8868\u7684\u5b57\u9762\u7d22\u5f15")
            expect(out).to_contain_text("\u8be5\u5750\u6807\u672a\u547d\u4e2d\u5b57\u9762\u7d22\u5f15\uff1b\u4e0d\u4ee3\u8868\u5355\u5143\u683c\u4e0d\u5b58\u5728\u3001\u7a7a\u767d\u6216\u4e3a\u96f6")
            expect(out).not_to_contain_text("\u672a\u627e\u5230\u5339\u914d\u6bb5\u843d")
            assert not list(dest.iterdir()) and {p.name:digest(p) for p in (word,excel,history,receipt)}==initial
            assert not blocked and not errors,(blocked,errors)
            print(json.dumps({"base":"203be5e","browser":browser.version,"headless":True,"directCoordinate":initial_read["cellAddress"],"directItems":len(initial_read["items"]),
              "directCoordinateNotice":first_text,"scopedConsent":ticket["note"],"emptyCoordinate":data["cellAddress"],"emptyItems":len(data["items"]),"emptyCoordinateNotice":out.inner_text(),
              "outputFiles":len(list(dest.iterdir())),"sourceShaUnchanged":True,"externalRequests":len(blocked),"jsErrors":len(errors),"modelCalls":0},ensure_ascii=True,indent=2))
            browser.close()
    finally:
        http.shutdown();http.server_close()
        with s.EXCERPTS.lock:jobs=list(s.EXCERPTS.jobs.values())
        for job in jobs:job.cancel()
        s.GOAL_HOST.bind_project("alice",None)
