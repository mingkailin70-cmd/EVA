"""One local workbench task, synthetic DOCX + XLSX, explicit reads and preview/cancel."""
from pathlib import Path
import os,sys,tempfile,threading,json,hashlib
from contextlib import closing
import zipfile,xml.etree.ElementTree as ET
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
    def unexpected(*args,**kwargs):
        raise AssertionError("actual model invocation forbidden in this fixture")
    s.AGENT._planner=unexpected
    s.model_port=unexpected
    s.infer_step=lambda *_:json.dumps(["project.search_passages"])
    d=base/"synthetic";d.mkdir()
    word=d/"contract.docx";excel=d/"budget.xlsx"
    # Each approved source literally records the same item and a different number.
    # No source is asserted independent, truthful, newer, or authoritative.
    word_text="采购预算 1,000.50元（合同草案）"
    excel_text="采购预算 1,200元（预算表）"
    docx(word,word_text)
    fixture(excel,value=excel_text,sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData>')
    initial={word.name:digest(word),excel.name:digest(excel)}
    project=s.PROJECTS.register("alice","synthetic-budget",str(d),xlsx_grant=GRANT)
    s.PROJECTS.select("alice",project)
    with closing(s.connect()) as db,db:
        db.execute("insert into memory_access(session) values('alice')")
    http=s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler);s.PORT=http.server_port
    origin=f"http://127.0.0.1:{s.PORT}"
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel="msedge",headless=True,chromium_sandbox=True,
                args=["--disable-background-networking","--disable-component-update","--no-first-run"])
            context=browser.new_context()
            blocked=[]
            def only_loopback(route):
                if route.request.url.startswith(origin+"/"):route.continue_()
                else:
                    blocked.append(route.request.url.split("?")[0]);route.abort()
            context.route("**/*",only_loopback)
            page=context.new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
            page.set_default_timeout(7000)
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+"/agent")
            expect(page.locator("#project-picker option")).to_have_count(1)
            project_box=page.locator("#project-results")
            def confirm_read(action):
                with page.expect_response(lambda r:r.url.endswith("/project-preview") and r.request.post_data_json.get("action")=="confirm") as response:
                    action()
                assert response.value.status==200,response.value.text()
                body=response.value.json()
                assert body["writes"]==0
                return body,body["observations"][0]["data"]
            def direct(query):
                page.fill("#kb-query",query);page.click("#kb-search")
                return confirm_read(lambda:page.click("#project-confirm"))

            _,complete=direct("采购预算")
            assert complete["matchedFiles"]==2 and complete["matchedPassages"]==2
            assert complete["matchedContentVersions"]==2
            by={v["file"]:v for v in complete["items"]}
            assert set(by)=={word.name,excel.name}
            assert by[word.name]["quote"]==word_text and by[excel.name]["quote"]==excel_text
            assert by[word.name]["locator"]=="paragraph" and by[word.name]["number"]==1
            assert by[excel.name]["locator"]=="xlsx_cell" and by[excel.name]["sheet"]==GRANT["sheet"] and by[excel.name]["cell"]=="A1"
            for name,item in by.items():
                assert item["content_sha256"]==initial[name]
                expect(project_box.locator("#kb-source-"+item["ref"])).to_contain_text(item["quote"])
            expect(project_box).to_contain_text("不同摘要也不证明来源独立")
            assert not complete["conflicts"]  # A difference is NOT a truth or conflict decision.
            review,=complete["comparison"]["amountReviews"]
            assert (review["metric"],review["unit"],review["status"])==("采购预算","元","needs_review")
            expected={by[word.name]["ref"]:"1,000.50",by[excel.name]["ref"]:"1,200"}
            assert {e["ref"]:e["amount"] for e in review["entries"]}==expected
            line=project_box.locator("p").filter(has_text="金额不同，请核对期间和口径")
            expect(line).to_have_count(1)
            for ref,amount in expected.items():
                expect(line).to_contain_text(amount+"元")
                link=line.locator('a[href="#kb-source-'+ref+'"]')
                expect(link).to_have_count(1)
                link.click()
                expect(project_box.locator("#kb-source-"+ref)).to_be_visible()
            assert "隐藏源秘密词" not in json.dumps(complete,ensure_ascii=False)

            insufficient_body,insufficient=direct("采购预算 付款确认")
            assert insufficient["items"]==[] and insufficient["matchedPassages"]==0
            coverage=insufficient["coverage"]
            assert coverage["state"]=="incomplete" and coverage["missingTerms"]==["付款确认"]
            partial=coverage["partialEvidence"]["items"]
            assert partial and all("采购预算" in x["quote"] for x in partial)
            assert "excerptOffer" not in insufficient_body
            assert not insufficient.get("comparison",{}).get("amountReviews")
            expect(project_box).to_contain_text("未匹配词项：付款确认")
            expect(project_box).to_contain_text("不支持完整结论")

            # Same explicit query, same project, user chooses only already delivered references.
            panel=page.locator("#outline-action");out=page.locator("#outline-list")
            topic="采购预算核查";pending="付款确认单（待人工补查）"
            checklist={"topic":topic,"pending":pending}
            def read_outline(query):
                page.fill("#outline-question","采购预算");page.click("#outline-start")
                panel.locator("input").fill(query);panel.get_by_role("button",name="核对本步范围").click()
                return confirm_read(lambda:panel.get_by_role("button",name="同意仅本次读取").click())

            # 全项目检索同样要显示部分命中，但不能将其当作可导出的完整结果。
            # 首步资料不足，后续重排只能看状态和数量。
            original=s.infer_step
            def suggest(prompt, raw):
                data=json.loads(raw)
                if not data["completed"]:
                    return json.dumps(["project.search_passages","web.search","plan.review"])
                assert data=={"available":["web.search","plan.review"],"completed":["project.search_passages partial 0"]}
                return json.dumps(["plan.review","web.search"])
            s.infer_step=suggest
            limited_body,limited=read_outline("采购预算 付款确认")
            assert not limited["items"] and "excerptOffer" not in limited_body
            expect(out).to_contain_text("未匹配词项：付款确认")
            expect(out).to_contain_text("不支持完整结论")
            for item in partial:expect(out).to_contain_text(item["quote"])
            expect(out.locator("fieldset input[type=checkbox]")).to_have_count(0)

            with page.expect_response("**/api/agent/outline") as reply:
                panel.get_by_role("button",name="让本地模型建议剩余顺序").click()
            assert reply.value.request.post_data_json["results"]==[{"state":"partial","count":0}]
            assert reply.value.status==200
            expect(panel.locator("[data-next]").first).to_have_attribute("data-next","plan.review")
            panel.locator("[data-next]").first.click()
            expect(panel.get_by_role("button",name="同意只读今日计划和目标进度")).to_be_visible()
            page.click("#outline-stop")
            s.infer_step=original

            def open_checklist():
                unified_body,unified=read_outline("采购预算")
                assert unified_body.get("excerptOffer") and unified["comparison"]["amountReviews"]==[review]
                assert {x["ref"] for x in unified["items"]}==set(expected)
                checks=out.locator("fieldset input[type=checkbox]");expect(checks).to_have_count(2)
                for check in checks.all():check.check()
                out.locator("fieldset select").select_option("checklist")
                out.locator("fieldset textarea").nth(0).fill(topic)
                out.locator("fieldset textarea").nth(1).fill(pending)
                return unified
            def submit(label):
                with page.expect_response("**/api/agent/project-preview") as response:
                    out.get_by_role("button",name=label).click()
                return response.value
            def preview_checklist():
                result=submit("预览 DOCX 保存范围")
                assert result.ok and list(dest.iterdir())==[],result.text()
                req=result.request.post_data_json
                assert set(req)=={"action","session","offer","refs","checklist"}
                assert set(req["refs"])==set(expected) and req["checklist"]==checklist
                assert result.json()["checklist"]==checklist and result.json()["writes"]==0
                section=out.locator("fieldset section")
                expect(section).to_contain_text("资料核查清单预览（待人工核对）")
                expect(section).to_contain_text("核查主题（用户录入）："+topic)
                expect(section).to_contain_text("待补/待核项（用户录入，未核实）："+pending)
                expect(section).to_contain_text("不证明该待核项不存在或来源独立")
                for item in complete["items"]:
                    expect(section).to_contain_text(item["quote"])
                    expect(section).to_contain_text(item["ref"])
                    expect(section).to_contain_text(item["content_sha256"])
                return result
            open_checklist();preview=preview_checklist()
            cancel=submit("放弃摘录")
            assert cancel.ok and list(dest.iterdir())==[],cancel.text()
            req=preview.request.post_data_json
            open_checklist();second=preview_checklist()
            saved=submit("确认保存一次 DOCX 副本")
            assert saved.ok and saved.json()["state"]=="saved" and saved.json()["writes"]==1,saved.text()
            target=dest/saved.json()["filename"]
            assert list(dest.iterdir())==[target] and digest(target)==saved.json()["sha256"]
            with zipfile.ZipFile(target) as z:
                tree=ET.fromstring(z.read("word/document.xml"))
                paras=["".join(x.itertext()) for x in tree.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p")]
            assert "资料核查主题（用户录入）："+topic in paras
            assert "待补/待核项（用户录入，未核实）："+pending in paras
            assert "下列原文为用户选择的并列资料，不证明该待核项不存在或来源独立。" in paras
            for item in complete["items"]:
                assert item["quote"] in paras and "引用："+item["ref"] in paras and "文件 SHA-256："+item["content_sha256"] in paras
            assert len([x for x in paras if x.startswith("来源位置：")])==2
            assert {word.name:digest(word),excel.name:digest(excel)}==initial
            assert not blocked and not errors,(blocked,errors)
            print(json.dumps({
                "baseline":"joint-e567-r1:8BDED458EA4CB09F9997226FBE3C00D46782E105EA1D0236B117D995DC2A29D0",
                "browser":browser.version,"headless":True,"model_calls":0,
                "scope":{"approvedFiles":[word.name,excel.name],"approvedSheet":GRANT["sheet"],"hiddenSheetTextExposed":False},
                "same_item":{"query":"采购预算","matchedFiles":complete["matchedFiles"],"byteVersions":complete["matchedContentVersions"],
                    "sources":[{k:item[k] for k in ("file","file_id","locator","number","start","end","quote","ref","content_sha256") if k in item}|({"sheet":item["sheet"],"cell":item["cell"]} if "cell" in item else {}) for item in complete["items"]],
                    "automaticConflictCount":len(complete["conflicts"]),"hostAmountReview":review,"directAnchorLinksVerified":True,"outlineAmountReviewVerified":True,"humanReview":"两个合成文档记录采购预算1,000.50元/1,200元，数字不一致需核对；不能判定哪个正确或证明来源独立"},
                "insufficient":{"query":"采购预算 付款确认","matchedPassages":insufficient["matchedPassages"],"missingTerms":coverage["missingTerms"],
                    "partialRefs":[x["ref"] for x in partial],"partialOffer":False},
                "preview":{"http":preview.status,"refs":req["refs"],"writesBeforeCancel":0,"cancelHttp":cancel.status,"cancelOutputFiles":0,"secondPreviewHttp":second.status,"saveHttp":saved.status,"outputFiles":len(list(dest.iterdir())),"outputSha256":digest(target),"checklist":checklist,"readbackParagraphs":paras},
                "sourceShaBeforeAfterEqual":True,"externalPageRequests":len(blocked),"jsErrors":len(errors)
            },ensure_ascii=True,indent=2))
            browser.close()
    finally:
        http.shutdown();http.server_close()
        # Existing direct KB requests may reserve an unused 60s excerpt offer.
        # Close only this isolated fixture's outstanding offers and read bindings.
        with s.EXCERPTS.lock:
            jobs=list(s.EXCERPTS.jobs.values())
        for job in jobs:job.cancel()
        s.GOAL_HOST.bind_project("alice",None)
