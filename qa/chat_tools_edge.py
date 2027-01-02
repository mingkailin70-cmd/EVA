"""Edge + 实际宿主和临时业务库。仅模型输出与公网响应使用合成数据。"""
from contextlib import closing
from pathlib import Path
import json
import os
import tempfile
import threading
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import sync_playwright, expect


class Scripted:
    status = "ready"

    def ready(self):
        return True

    def stream(self, *args, **kwargs):
        if self.tool=="reminder_revision":
            body=json.loads(args[3])
            assert body["previous_unexecuted_proposal"]["tool"]=="reminders.create"
            assert body["current_request"]=="往后挪半小时"
            from datetime import datetime,timedelta
            changed=datetime.fromisoformat(body["previous_unexecuted_proposal"]["query"][:16])+timedelta(minutes=30)
            yield "@EVA:"+json.dumps(dict(tool="reminders.create",query=f"{changed:%Y-%m-%d %H:%M} 合成演练"))
            return
        if self.tool=="pseudo_card":
            yield "好的。"
            yield "请核对以下待执行"
            yield "的提案：\n工具：tasks.list\n确认执行吗？"
            return
        if self.tool=="unsupported":
            yield "先说明一下。"
            yield "我已经帮你"
            yield "添加了提醒。"
            return
        if self.tool=="mixed":
            yield "已完成合成操作；"
            yield "@EV"
            yield 'A:{"tool":"web.search","query":"hidden-control"}'
            return
        if self.tool=="brief":
            assert args[1].count("120字")==1
            assert args[3]=="请简洁回答，说明风的成因" and "一段成文" in args[1]
            yield "空气流动形成风。"
            return
        if self.tool=="length":
            self.passes.append(args[0])
            assert len(self.passes)==1 and args[3]=="改写成通知，不超过八字。"
            assert "限8字" in args[1] and "120字" not in args[1]
            yield "未经批准不得"
            yield "搬走十五箱物资。"
            return
        if self.tool in ("retry_grant","retry_revoke","retry_cancel"):
            import server as s
            self.passes.append(args[0])
            if len(self.passes)==1:
                yield "@EVA:{"
                if self.tool=="retry_grant":
                    with closing(s.connect()) as db,db:
                        db.execute("insert into memory_access values('retry_owner')")
                return
            if self.tool=="retry_revoke":
                with closing(s.connect()) as db,db:
                    db.execute("delete from memory_access where session='retry_owner'")
                yield "撤权后的合成文本"
                self.drained=True
                return
            assert self.tool=="retry_cancel"
            self.started.set()
            assert self.release.wait(10)
            yield "取消后不可保存"
            self.drained=True
            return
        if self.tool=="context_retry":
            assert "120字" not in args[1]
            self.passes.append(args[0])
            if len(self.passes)==1:
                self.original=args[2:]
                yield "@EVA:{"
            else:
                assert args[2:]==self.original and args[2] and args[2][-1]["content"]=="未经批准不得搬走十五箱物资。"
                assert "重新判断" in args[1] and "@EVA:{" not in args[3]
                yield "需要先获得批准。"
            return
        if self.tool=="adaptive":
            self.passes.append(args[0])
            if args[0]=="off":
                self.first=args[2:]
                yield '@EVA:{"reasoning":"high"}'
            else:
                assert "120字" not in args[1]
                assert args[0]=="high" and args[2:]==self.first
                assert '{"reasoning":"high"}' not in args[1]
                yield "推理完成的合成答复"
            return
        if self.tool=="scope_question":
            if "重新判断" not in args[1]:
                yield "@EVA:{"
                return
            yield '@EVA:{"tool":"tasks.conflicts","query":"invalid-scope"}'
            return
        if self.tool=="plan.review":
            yield "@EVA:"+json.dumps(dict(tool=self.tool,query="今日"))
            return
        if self.tool=="plan.week_slots":
            yield "@EVA:"+json.dumps(dict(tool=self.tool,query="下周"))
            return
        if self.tool in ("tasks.list","tasks.conflicts","tasks.suggest_move"):
            yield "@EVA:"+json.dumps(dict(tool=self.tool,query="明天"))
            return
        if self.tool=="offline_turn":
            assert "web.search " not in args[1] and "tasks.list " in args[1]
            assert args[3]=="不要联网，直接说说原理。"
            yield '@EVA:{"tool":"web.search","query":"blocked-query"}'
            return
        if self.tool=="revise":
            body=json.loads(args[3])
            assert body=={"previous_unexecuted_proposal":{"tool":"web.search","query":"atlas"},
                          "current_request":"只看最近三个月的"}
            yield '@EVA:{"tool":"web.search","query":"atlas 最近三个月"}'
            return
        if self.tool=="revoke":
            import server as s
            yield "撤销前的片段"
            with closing(s.connect()) as db,db:
                db.execute("delete from memory_access where session='default'")
                db.execute("insert into memory_access values('default')")
            yield "不可展示的后续片段"
            self.drained=True
            return
        if kwargs.get("max_tokens")==512:
            assert not args[2]
            data=json.loads(args[3])
            if "passages" in data:
                assert data=={"question":"资料里的编号是多少？","passages":[{"number":1,"quote":"atlas catalogue 983"}]},data
                yield '{"answer":"片段给出的编号为983。","sources":[1]}'
                return
            assert data=={"titles":[{"number":1,"title":"Atlas overview"},{"number":2,"title":"Atlas handbook"}],"question":"哪个条目看起来像手册？"}
            yield "第 2 条的标题包含 handbook。"
            return
        yield "@EV"
        yield "A:" + json.dumps(dict(tool=self.tool, query="atlas"))


def check(root, plan=False):
    if plan:os.environ["EVA_PROJECT_GOALS"]="1"
    os.environ.update(EVA_NO_MODEL="1", EVA_DB=str(root/"main.db"), EVA_PROJECT_DB=str(root/"projects.db"))
    import server as s
    import public_web as web
    s.initialize()
    s.engine = Scripted()
    directory = root/"docs"
    directory.mkdir()
    file = directory/"demo.txt"
    file.write_text("atlas catalogue 983", encoding="utf8")
    project = s.PROJECTS.register("default", "sample", str(directory))
    s.PROJECTS.select("default", project)
    with closing(s.connect()) as db, db:
        db.execute("insert into memory_access values('default')")
        db.execute("insert into entries(kind,content) values('task','synthetic review')")
    calls = []
    web.network = lambda: 1

    def fetch(url, route, guard, events):
        guard()
        calls.append(url)
        assert urlsplit(url).hostname=="cn.bing.com"
        words=parse_qs(urlsplit(url).query)["q"]
        assert words in (["atlas"],["atlas archive"])
        html='<title>Fixture</title><h2><a href="https://developer.mozilla.org/en-US/">Atlas overview</a></h2><h2><a href="https://docs.python.org/3/">Atlas handbook</a></h2>'
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
        return html

    import origin_reader
    pages_read=[]
    def read_origin(url, route, guard):
        guard()
        pages_read.append(url)
        assert url in ("https://docs.python.org/3/","https://developer.mozilla.org/en-US/")
        html="<title>Guide</title><p>Atlas handbook describes a synthetic reference catalogue.</p>"
        if "mozilla.org" in url:
            html="<title>Guide</title><p>No matching content on this page.</p>"
        receipt=web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1,"article")
        receipt.update(trust="origin_tls",peer="8.8.8.8",addresses=["8.8.8.8"],resolver="dns.google",redirects=0)
        return html,receipt
    origin_reader.read=read_origin
    web.fetch = fetch
    with s.ThreadingHTTPServer(("127.0.0.1",0),s.Handler) as http, sync_playwright() as pw:
        s.PORT = http.server_port
        threading.Thread(target=http.serve_forever,daemon=True).start()
        browser = pw.chromium.launch(channel="msedge",chromium_sandbox=True)
        try:
            page=browser.new_context().new_page()
            page.set_default_timeout(6500)
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{s.PORT}/")
            box=page.locator("#chat section")
            run=box.locator("button").first

            def propose(tool):
                s.engine.tool=tool
                page.fill("#query","合成流程检查")
                with page.expect_response("**/api/chat") as exchange:
                    page.click("#send")
                last=json.loads(exchange.value.text().splitlines()[-1])
                assert last.get("done"),(tool,last.get("error"),errors)
                expect(page.locator("#query")).to_have_value("")
                expect(box).to_have_count(1)

            from tests.test_chat_numeric_compare import ChatNumericCompareTest
            from tests.test_project_kb_xlsx import GRANT
            ledgerOutput=tempfile.TemporaryDirectory(prefix="eva-report-output-")
            s.REPORT_OUTPUT=s.project_report.TempOutput(ledgerOutput.name)
            fixture=ChatNumericCompareTest()
            fixture.setUp()
            try:
                ledger=s.PROJECTS.register("default","ledger",str(fixture.csv.parent),
                    csv_grant={"name":"a.csv","sha256":fixture.left[1]},xlsx_grant=GRANT)
                s.PROJECTS.select("default",ledger)
                propose("project.compare_values")
                run.click()
                box.get_by_label("对齐方式").select_option("explicit_text_key")
                box.get_by_label("指标").fill("金额")
                box.get_by_label("单位").fill("元")
                for side,filename in (("左","a.csv"),("右",GRANT["name"])):
                    box.get_by_label(side+"文件").select_option(label=filename)
                    for name,value in zip(("键列","数值列","起始行","结束行"),("1","2","1","9")):
                        box.get_by_label(side+name).fill(value)
                box.get_by_label("右工作表").fill(GRANT["sheet"])
                run.click()
                expect(run).to_have_text("确认只读比较")
                if plan=="cancel":
                    from datetime import datetime,timedelta,timezone
                    box.get_by_label("报告格式").select_option("goal")
                    run.click()
                    box.get_by_role("checkbox").first.check()
                    def click_goal(name):box.get_by_role("button",name=name,exact=True).click()
                    click_goal("根据引用安排待办")
                    box.get_by_label("计划名称").fill("核对差异")
                    box.get_by_label("开始日期").fill((datetime.now(timezone.utc)+timedelta(days=4)).date().isoformat())
                    box.get_by_label("北京时间").fill("10:30")
                    box.get_by_label("计划步骤").fill("核对金额")
                    click_goal("预览引用计划")
                    expect(box).to_contain_text("以下待办尚未添加")
                    click_goal("取消计划")
                    expect(box).to_contain_text("已取消计划，未添加待办")
                    print("PASS comparison to goal preview and cancel")
                else:
                    box.get_by_label("报告格式").select_option("xlsx")
                    run.click()
                    expect(box).to_contain_text("A · 0.3 − 0.1 = 0.2")
                    expect(box).to_contain_text("键重复")
                    expect(box).not_to_contain_text("SECRET")
                    assert not list(Path(ledgerOutput.name).iterdir())
                    box.get_by_role("button",name="确认保存比较报告").click()
                    expect(box).to_contain_text("已保存并读回比较报告")
                    import hashlib,zipfile
                    report,=Path(ledgerOutput.name).glob("*.xlsx")
                    with zipfile.ZipFile(report) as z:assert z.testzip() is None
                    expect(box).to_contain_text(hashlib.sha256(report.read_bytes()).hexdigest())
                    print("PASS chat ledger CSV XLSX paired delta and duplicate, report bytes",report.stat().st_size)
            finally:
                s.PROJECTS.select("default",project)
                fixture.doCleanups()
                s.REPORT_OUTPUT=None
                ledgerOutput.cleanup()
            propose("web.search")
            run.click()
            expect(run).to_have_text("确认搜索")
            with page.expect_response("**/api/agent/research-desk"):
                page.evaluate("window.dispatchEvent(new StorageEvent('storage',{key:'eva.accessChanged'}))")
            expect(box).to_have_count(0)
            assert not calls
            propose("web.search")
            s.engine.tool="offline_turn"
            page.fill("#query","不要联网，直接说说原理。")
            with page.expect_response("**/api/chat") as blocked:
                page.click("#send")
            end=json.loads(blocked.value.text().splitlines()[-1])
            assert end["draftAccepted"] is False  # the new turn explicitly excludes this adapter
            assert end["proposalDiagnostics"]["failure"]=="excluded_capability"
            assert not end["toolProposal"] and "blocked-query" not in blocked.value.text()
            expect(box).to_have_count(0)
            assert not calls and "default" not in s.DRAFTS.items
            other=page.context.new_page()
            other.goto(page.url)
            propose("web.search")
            run.click()
            expect(run).to_have_text("确认搜索")
            other.evaluate("localStorage.setItem('eva.chatTurn.other','independent')")
            expect(run).to_have_text("确认搜索")
            with page.expect_response("**/api/agent/research-desk"), other.expect_response("**/api/personal?*") as refreshed:
                other.fill("#query","换个方向")
                other.click("#send")
            expect(box).to_have_count(0)
            expect(other.locator("#query")).to_have_value("")
            refreshed.value.finished()
            other.close()
            assert not calls
            propose("web.search")
            run.click()
            expect(run).to_have_text("确认搜索")
            old=next(iter(s.research_desk.jobs))
            box.get_by_text("修改范围",exact=True).click()
            expect(run).to_have_text("核对范围")
            assert old not in s.research_desk.jobs
            expect(box.locator("input")).to_be_enabled()
            run.click()
            expect(run).to_have_text("确认搜索")
            s.engine.tool="revise"
            page.fill("#query","只看最近三个月的")
            with page.expect_response("**/api/agent/research-desk"):
                page.click("#send")
            expect(box.locator("input")).to_have_value("atlas 最近三个月")
            expect(run).to_have_text("核对范围")
            assert not s.research_desk.jobs and not calls
            box.get_by_text("取消",exact=True).click()
            propose("web.search")
            run.click()
            expect(run).to_have_text("确认搜索")
            run.click()
            expect(box).to_contain_text("标题匹配 1/1 个检索词片段，正文未核实")
            expect(box).to_contain_text("Atlas handbook")
            assert len(calls)==1
            key=next(iter(s.research_desk.jobs))
            try:
                s.research_desk.ask_titles("another",key,"test",None)
                raise AssertionError("wrong session accepted")
            except PermissionError:
                pass
            with tempfile.TemporaryDirectory(prefix="eva-report-output-") as output:
                s.REPORT_OUTPUT=s.project_report.TempOutput(output)
                def press(label):
                    box.get_by_role("button",name=label,exact=True).click(timeout=4000)
                box.get_by_role("button",name="核对原页",exact=True).first.click()
                press("确认读取此原页")
                expect(box).to_contain_text("已按标题匹配选出另一候选")
                assert pages_read==["https://developer.mozilla.org/en-US/"]
                assert not list(Path(output).iterdir())
                press("取消读取")
                expect(box).to_contain_text("已取消读取")
                expect(box.get_by_role("button",name="确认读取此原页")).to_have_count(0)
                assert pages_read==["https://developer.mozilla.org/en-US/"]
                press("核对原页")
                press("确认读取此原页")
                expect(box.locator("blockquote")).to_contain_text("synthetic reference")
                assert pages_read==["https://developer.mozilla.org/en-US/","https://docs.python.org/3/"]
                prior_reads=list(pages_read)
                press("查看多源核验")
                expect(box).to_contain_text("目前没有可用于双源陈述核验的候选对")
                expect(box.get_by_role("button",name="确认比较两页原文")).to_have_count(0)
                press("关闭来源核验")
                assert pages_read==prior_reads
                press("预览原页摘录报告")
                expect(box).to_contain_text("尚未写入")
                assert not list(Path(output).iterdir())
                press("确认新建 Word 文档")
                expect(box).to_contain_text("已保存并读回 Word 文档")
                import hashlib
                doc,=Path(output).glob("*.docx")
                expect(box).to_contain_text(hashlib.sha256(doc.read_bytes()).hexdigest())
                print("PASS chat search to origin to verified DOCX",doc.stat().st_size)
                s.REPORT_OUTPUT=None
            box.locator("input[type=checkbox]").check()
            page.fill("#query","哪个条目看起来像手册？")
            page.click("#send")
            expect(box).to_contain_text("第 2 条的标题包含 handbook")
            assert key not in s.research_desk.jobs
            with closing(s.connect()) as db:
                assert not db.execute("select 1 from messages where content like '%手册%' or content like '%handbook%'").fetchone()
            propose("web.search")
            run.click()
            expect(run).to_have_text("确认搜索")
            run.click()
            press("换一组公开检索词")
            box.get_by_label("新的公开检索词").fill("atlas archive")
            press("预览新检索词")
            expect(box).to_contain_text("仅向 Bing 发送「atlas archive」")
            assert len(calls)==2 and len(pages_read)==2
            press("确认补充搜索")
            expect(box).to_contain_text("补充搜索「atlas archive」返回 2 条可展示链接")
            expect(box).to_contain_text("没有新增链接，重复结果不能作为独立证据")
            assert len(calls)==3 and len(pages_read)==2
            assert parse_qs(urlsplit(calls[-1]).query)["q"]==["atlas archive"]
            propose("project.search_passages")
            run.click()
            expect(run).to_have_text("同意本次读取")
            run.click()
            expect(box).to_contain_text("atlas catalogue 983")
            box.locator("input[type=checkbox]").check()
            page.fill("#query","资料里的编号是多少？")
            page.click("#send")
            confirm=box.get_by_text("确认重新读取并回答",exact=True)
            expect(confirm).to_be_visible()
            expect(box).not_to_contain_text("片段给出的编号为983")
            from kb_excerpt_copy import ExcerptRegistry
            with tempfile.TemporaryDirectory(prefix="eva-report-output-") as out:
                s.EXCERPTS=ExcerptRegistry(out)
                with page.expect_response("**/api/agent/project-preview") as result:
                    confirm.click()
                assert result.value.json()["completion"]=="project_passage_answer",result.value.text()
                expect(box).to_contain_text("片段给出的编号为983")
                expect(box).to_contain_text("[1] demo.txt")
                assert result.value.json().get("excerptOffer")
                if plan:
                    from datetime import datetime,timedelta,timezone
                    press("根据引用安排待办")
                    box.get_by_label("计划名称").fill("整理项目证据")
                    box.get_by_label("开始日期").fill((datetime.now(timezone.utc)+timedelta(days=3)).date().isoformat())
                    box.get_by_label("北京时间").fill("10:30")
                    box.get_by_label("计划步骤").fill("复核资料\n核对编号")
                    press("预览引用计划")
                    expect(box).to_contain_text("以下待办尚未添加")
                    with closing(s.connect()) as db:
                        assert db.execute("select count(*) from entries").fetchone()[0]==1
                    if plan=="cancel":
                        press("取消计划")
                        expect(box).to_contain_text("已取消计划，未添加待办")
                        with closing(s.connect()) as db:
                            assert db.execute("select count(*) from entries").fetchone()[0]==1
                            assert db.execute("select count(*) from goal_projects").fetchone()[0]==0
                        assert not errors and not list(Path(out).iterdir())
                        print("PASS chat citation plan cancelled, zero writes")
                        return
                    press("确认加入日程")
                    expect(box).to_contain_text("添加 2 项待办")
                    with closing(s.connect()) as db:
                        assert db.execute("select count(*) from entries").fetchone()[0]==3
                        assert db.execute("select count(*) from goal_projects").fetchone()[0]==1
                    assert not list(Path(out).iterdir()) and not errors
                    print("PASS chat citations to two verified tasks in isolated SQLite")
                    return
                press("预览引用副本")
                expect(box).to_contain_text("仅保存原文引用")
                assert not list(Path(out).iterdir())
                press("确认保存引用副本")
                expect(box).to_contain_text("已保存并读回引用副本")
                artifact,=Path(out).iterdir()
                raw=artifact.read_bytes()
                assert b"atlas catalogue 983" in raw and "片段给出的编号".encode() not in raw
                expect(box).to_contain_text(hashlib.sha256(raw).hexdigest())
                s.EXCERPTS=None
                print("PASS chat cited excerpt save and readback",len(raw))
            with closing(s.connect()) as db:
                assert not db.execute("select 1 from messages where content like '%编号%' or content like '%catalogue%'").fetchone()
            propose("plan.review")
            with page.expect_response("**/api/chat/agenda") as pending:
                run.click()
            review=pending.value.json()
            assert review["state"]=="preview_only" and review["writes"]==0 and review["scope"]=="今天"
            assert review["note"] and "目标进度" in review["note"]
            expect(box.locator("p").first).to_have_text(review["note"])
            propose("tasks.list")
            with page.expect_response("**/api/chat/discard"):
                box.get_by_text("取消",exact=True).click()
            assert "default" not in s.DRAFTS.items
            propose("plan.week_slots")
            for text in ("明天","下星期"):
                page.fill("#query",text)
                with page.expect_response("**/api/chat") as update:
                    page.click("#send")
                last=json.loads(update.value.text().splitlines()[-1])
                if text=="明天":
                    assert last["clarificationToken"] and not last["toolProposal"]
                    expect(box).to_have_count(0)
                else:
                    assert last["toolProposal"]["query"]=="下周"
                    assert last["toolProposal"]["tool"]=="plan.week_slots"
                    expect(box).to_have_count(1)
            with page.expect_response("**/api/chat/discard"):
                box.get_by_text("取消",exact=True).click()
            s.engine.tool="scope_question"
            page.fill("#query","帮我查查待办冲突")
            with page.expect_response("**/api/chat") as ask_scope:
                page.click("#send")
            asked=json.loads(ask_scope.value.text().splitlines()[-1])
            assert asked["clarificationToken"] and not asked["toolProposal"]
            assert "invalid-scope" not in ask_scope.value.text()
            expect(box).to_have_count(0)
            assert asked["proposalDiagnostics"]["initial"]=="invalid_json"
            choices=page.locator(".scope-choices button")
            expect(choices).to_have_count(3)
            page.fill("#query","保留已有内容")
            choices.nth(1).click()
            expect(page.locator("#query")).to_have_value("保留已有内容")
            page.fill("#query","")
            choices.nth(0).click()
            choices.nth(1).click()
            expect(page.locator("#query")).to_have_value("明天")
            expect(box).to_have_count(0)
            with page.expect_response("**/api/chat") as supply_scope:
                page.click("#send")
            supplied=json.loads(supply_scope.value.text().splitlines()[-1])
            expect(choices).to_have_count(0)
            assert supplied["draftAccepted"] and supplied["toolProposal"]["tool"]=="tasks.conflicts"
            assert supplied["toolProposal"]["query"]=="明天"
            assert supplied["toolProposal"]["draftToken"]!=asked["clarificationToken"]
            expect(box).to_have_count(1)
            with page.expect_response("**/api/chat/discard"):
                box.get_by_text("取消",exact=True).click()
            propose("tasks.conflicts")
            old_token=s.DRAFTS.items["default"][1]
            page.fill("#query","请把查询范围改为未来七天。")
            with page.expect_response("**/api/chat") as changed_scope:
                page.click("#send")
            result=json.loads(changed_scope.value.text().splitlines()[-1])
            revised_scope=result["toolProposal"]
            assert result["draftAccepted"] is True
            assert revised_scope["query"]=="未来7天" and revised_scope["tool"]=="tasks.conflicts"
            assert revised_scope["draftToken"]!=old_token and result["model"]=="本机提议管理"
            expect(box).to_have_count(1)
            with page.expect_response("**/api/chat/agenda") as scope_receipt:
                run.click()
            checked=scope_receipt.value.json()
            assert checked["scope"]=="未来7天" and checked["writes"]==0
            for tool in ("tasks.list","tasks.conflicts"):
                propose(tool)
                with page.expect_response("**/api/chat/agenda") as pending:
                    run.click()
                result=pending.value.json()
                assert result["scope"]=="明天" and result["tool"]==tool and not result["writes"]
                expect(box.locator("p").first).to_have_text(result["note"])
                assert "default" not in s.DRAFTS.items
            propose("plan.week_slots")
            expect(page.locator("#week-slots")).not_to_be_visible()
            run.click()
            expect(page.locator("#week-slots")).to_be_visible()
            expect(page.locator("#week-confirm")).not_to_be_visible()
            from datetime import datetime, timedelta, timezone
            due=(datetime.now(timezone(timedelta(hours=8)))+timedelta(days=1)).replace(
                hour=11,minute=0,second=0,microsecond=0).astimezone(timezone.utc).isoformat()
            with closing(s.connect()) as db,db:
                db.executemany("insert into entries(kind,content,due) values('task',?,?)",
                               [("first",due),("second",due)])
            propose("tasks.suggest_move")
            with page.expect_response("**/api/chat/agenda") as preview:
                run.click()
            assert preview.value.json()["plan"]["proposal"]
            expect(page.locator("#task-plan")).to_contain_text("确认改期")
            page.locator("#task-plan").get_by_text("保持原样").click()
            expect(page.locator("#task-plan")).to_be_hidden()
            with closing(s.connect()) as db,db:
                assert db.execute("select count(*) from entries where due=?",(due,)).fetchone()[0]==2
                db.execute("delete from entries where due=?",(due,))
            def send_reminder(text, *, accepted=False):
                page.fill("#query",text)
                with page.expect_response("**/api/chat") as resp:
                    page.click("#send")
                result=json.loads(resp.value.text().splitlines()[-1])
                expect(box.get_by_text("确认添加提醒",exact=True)).to_be_visible()
                assert result["draftAccepted"] is accepted
                return result["toolProposal"]
            first=send_reminder("明天上午十点提醒我合成演练")
            with page.expect_response("**/api/chat/discard"):
                box.get_by_text("取消",exact=True).click()
            with closing(s.connect()) as db:
                assert db.execute("select count(*) from entries").fetchone()[0]==1
            cancelled=send_reminder("我最近比较忙，请创建提醒。标题为「合成取消」，时间：后天十点。")
            assert cancelled["reminder"]["title"]=="合成取消"
            assert cancelled["reminder"]["when"].endswith("10:00:00")
            page.fill("#query","取消当前提议，先不要保存了。")
            with page.expect_response("**/api/chat") as cancelled_reply:
                page.click("#send")
            last=json.loads(cancelled_reply.value.text().splitlines()[-1])
            assert last["draftAccepted"] is True
            assert last["draftStatus"]=="discarded" and not last["toolProposal"]
            expect(box.get_by_text("确认添加提醒",exact=True)).to_have_count(0)
            old=send_reminder("明天上午十点提醒我合成演练")
            s.engine.tool="reminder_revision"
            revised=send_reminder("往后挪半小时",accepted=True)
            assert "10:30" in revised["query"]
            def replay(draft):
                r=page.request.post(f"http://127.0.0.1:{s.PORT}/api/chat/reminder",
                    headers={"Origin":f"http://127.0.0.1:{s.PORT}"},
                    data=dict(session="default",action="confirm",draftToken=draft["draftToken"],query=draft["query"]))
                assert r.status==409
            replay(cancelled)
            replay(first)
            replay(old)
            def check_invalid_receipt(data,owner="default"):
                invalid=page.request.post(f"http://127.0.0.1:{s.PORT}/api/chat",
                    headers={"Origin":f"http://127.0.0.1:{s.PORT}"},
                    data=dict(session=owner,text="刚才那条提醒是几点？",receiptToken=data["receiptToken"]))
                assert invalid.status==200 and "失效" in invalid.text() and data["when"] not in invalid.text()
            for step in ("close","intervening","follow"):
                if step!="close":
                    send_reminder("明天上午十点半提醒我合成演练")
                with page.expect_response("**/api/chat/reminder") as receipt:
                    box.get_by_text("确认添加提醒",exact=True).click()
                receipt_data=receipt.value.json()
                assert receipt_data["state"]==("created" if step=="close" else "already_exists")
                expect(box).to_contain_text("实际时间 "+receipt_data["when"])
                if step=="close":
                    with page.expect_response("**/api/chat/discard") as closed:
                        box.get_by_text("关闭",exact=True).click()
                    assert closed.value.request.post_data_json["receiptToken"]==receipt_data["receiptToken"]
                    check_invalid_receipt(receipt_data)
                elif step=="intervening":
                    other=page.request.post(f"http://127.0.0.1:{s.PORT}/api/chat",
                        headers={"Origin":f"http://127.0.0.1:{s.PORT}"},
                        data=dict(session="default",text="明天上午十点提醒我新事项"))
                    assert other.status==200
                    check_invalid_receipt(receipt_data)
                else:
                    check_invalid_receipt(receipt_data,"other")
            page.fill("#query","刚才那条提醒是几点？")
            with page.expect_response("**/api/chat") as follow:
                page.click("#send")
            events=[json.loads(line) for line in follow.value.text().splitlines()]
            assert events[-1]["model"]=="本机提醒回执" and receipt_data["when"] in events[0]["text"]
            check_invalid_receipt(receipt_data)
            replay(revised)
            with closing(s.connect()) as db,db:
                assert [r[0] for r in db.execute("select due from entries where content='合成演练'")]==[revised["reminder"]["utc"]]
                db.execute("delete from entries where content='合成演练'")
            s.engine.tool="unsupported"
            page.fill("#query","请安排一下")
            with page.expect_response("**/api/chat") as unsupported:
                page.click("#send")
            from chat_capabilities import NO_ACTION
            assert "我已经帮你" not in unsupported.value.text()
            expect(page.locator("#chat")).to_contain_text(NO_ACTION)
            expect(page.locator("#chat")).not_to_contain_text("先说明一下。")
            with closing(s.connect()) as db:
                assert db.execute("select content from messages where role='assistant' order by rowid desc limit 1").fetchone()[0]==NO_ACTION
            s.engine.tool="pseudo_card"
            page.fill("#query","继续处理刚才的请求")
            with page.expect_response("**/api/chat") as pseudo:
                page.click("#send")
            from chat_capabilities import NO_CARD
            from qa.decode_metrics import displayed_text
            events=[json.loads(line) for line in pseudo.value.text().splitlines()]
            assert displayed_text(events)==NO_CARD and not events[-1]["toolProposal"]
            assert events[-1]["proposalDiagnostics"]["failure"]=="missing_card"
            assert "确认执行吗" not in pseudo.value.text() and "tasks.list" not in pseudo.value.text()
            expect(box).to_have_count(0)
            expect(page.locator("#chat")).to_contain_text(NO_CARD)
            with closing(s.connect()) as db:
                assert db.execute("select content from messages where role='assistant' order by rowid desc limit 1").fetchone()[0]==NO_CARD
            s.engine.tool="mixed"
            page.fill("#query","演示错误格式")
            with page.expect_response("**/api/chat") as mixed:
                page.click("#send")
            from qa.decode_metrics import displayed_text
            from chat_capabilities import MIXED_NOTICE
            events=[json.loads(line) for line in mixed.value.text().splitlines()]
            assert displayed_text(events)==MIXED_NOTICE and not events[-1]["toolProposal"]
            assert events[-1]["proposalDiagnostics"]["mixed_kind"]=="leading_text"
            assert "hidden-control" not in mixed.value.text()
            expect(page.locator("#chat")).to_contain_text(MIXED_NOTICE)
            expect(page.locator("#chat")).not_to_contain_text("已完成合成操作")
            with closing(s.connect()) as db:
                assert db.execute("select content from messages where role='assistant' order by rowid desc limit 1").fetchone()[0]==MIXED_NOTICE
            s.engine.tool="brief"
            page.fill("#query","请简洁回答，说明风的成因")
            with page.expect_response("**/api/chat") as short:
                page.click("#send")
            events=[json.loads(line) for line in short.value.text().splitlines()]
            assert events[-1]["lengthCheck"]["withinTarget"]
            with closing(s.connect()) as db:
                assert db.execute("select content from messages where role='user' order by rowid desc limit 1").fetchone()[0]=="请简洁回答，说明风的成因"
            s.engine.tool="length"
            s.engine.passes=[]
            page.fill("#query","改写成通知，不超过八字。")
            with page.expect_response("**/api/chat") as revised_reply:
                page.click("#send")
            events=[json.loads(line) for line in revised_reply.value.text().splitlines()]
            check=events[-1]["lengthCheck"]
            assert not check["revised"] and not check["withinLimit"] and s.engine.passes==["off"]
            original="未经批准不得搬走十五箱物资。"
            assert displayed_text(events)==original and check["chars"]==len(original)
            expect(page.locator("#metric")).to_contain_text("已保留完整答复")
            with closing(s.connect()) as db:
                assert db.execute("select count(*) from messages where content=?",(original,)).fetchone()[0]==1
            s.engine.tool="context_retry"
            s.engine.passes=[]
            page.fill("#query","那要先做什么？")
            with page.expect_response("**/api/chat") as recovered:
                page.click("#send")
            events=[json.loads(line) for line in recovered.value.text().splitlines()]
            assert s.engine.passes==["off","off"] and not events[-1]["toolProposal"]
            assert displayed_text(events)=="需要先获得批准。"
            assert events[-1]["proposalDiagnostics"]=={"initial":"invalid_json"}
            for mode,expected in (("retry_grant",["off"]),("retry_revoke",["off","off"])):
                s.engine.tool=mode
                s.engine.passes=[]
                s.engine.drained=False
                expired=page.request.post(f"http://127.0.0.1:{s.PORT}/api/chat",
                    headers={"Origin":f"http://127.0.0.1:{s.PORT}"},
                    data=dict(session="retry_owner",text="检查再次生成时的权限"))
                events=[json.loads(line) for line in expired.text().splitlines()]
                assert events[-1]["discard"] and not displayed_text(events) and s.engine.passes==expected
                assert s.engine.drained==(mode=="retry_revoke")
                with closing(s.connect()) as db:
                    assert not db.execute("select 1 from messages where session='retry_owner'").fetchone()
            s.engine.tool="retry_cancel"
            s.engine.started=threading.Event()
            s.engine.release=threading.Event()
            s.engine.passes=[]
            s.engine.drained=False
            page.fill("#query","检查再次生成时取消")
            page.click("#send")
            try:
                assert s.engine.started.wait(6)
                with page.expect_response("**/api/chat/cancel") as stopped:
                    page.click("#stop")
                assert stopped.value.status in (200,202)
            finally:
                s.engine.release.set()
            expect(page.locator("#send")).to_be_visible()
            s.engine.tool="adaptive"
            s.engine.passes=[]
            page.fill("#query","比较多个约束对计划的影响，限6字。")
            with page.expect_response("**/api/chat") as response:
                page.click("#send")
            events=[json.loads(line) for line in response.value.text().splitlines()]
            assert events[-1]["done"] and not events[-1].get("toolProposal")
            assert [e["reasoning"] for e in events if "reasoning" in e]==["off","high"]
            assert s.engine.passes==["off","high"]
            assert events[-1]["lengthCheck"]==dict(maxChars=6,chars=9,originalChars=9,revised=False,withinLimit=False)
            expect(page.locator("#chat")).to_contain_text("推理完成的合成答复")
            expect(box).to_have_count(0)
            assert s.engine.drained
            with closing(s.connect()) as db:
                assert not db.execute("select 1 from messages where content in ('检查再次生成时取消','取消后不可保存')").fetchone()
            s.engine.drained=False
            s.engine.tool="revoke"
            page.fill("#query","检查中途授权变化")
            with page.expect_response("**/api/chat") as response:
                page.click("#send")
            events=[json.loads(line) for line in response.value.text().splitlines()]
            assert events[-1]["discard"] and s.engine.drained
            assert any(e.get("text")=="撤销前的片段" for e in events)
            assert not any("不可展示" in str(e) for e in events)
            expect(page.locator("#chat")).not_to_contain_text("撤销前的片段")
            expect(page.locator("#query")).to_have_value("检查中途授权变化")
            expect(box).to_have_count(0)
            assert not errors and len(calls)==3
            with closing(s.connect()) as db:
                assert not db.execute("select 1 from messages where content like '%授权变化%' or content like '%片段%'").fetchone()
                assert [tuple(r) for r in db.execute("select content,done from entries")]==[("synthetic review",0)]
            assert file.read_text(encoding="utf8")=="atlas catalogue 983"
            print("PASS: scope invalidation, cross-tab turn, edit and re-propose, search receipt, project source, plan, midstream ACL change, original data")
        finally:
            browser.close()
            http.shutdown()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as d:
        import sys
        check(Path(d), "cancel" if "--cancel-plan" in sys.argv else "--plan" in sys.argv)
