"""真实 Edge，合成文件和临时库，脚本规划器。仅手动运行。"""
from pathlib import Path
import os,sys,tempfile,threading,json
from contextlib import closing
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
 base=Path(tmp)
 os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=os.environ.get('EVA_ENGINE_ASSETS',str(root)))
 import server as s
 from tests.test_project_kb_xlsx import fixture,GRANT
 s.initialize()
 s.infer_step=lambda prompt,raw:'[]' if prompt.endswith('帮我弄一下') else json.dumps(['web.search','project.search_passages','plan.review'])
 d=base/'synthetic';d.mkdir()
 fixture(d/'budget.xlsx')
 (d/'contract.txt').write_text('合同已经签署，供合成验证。','utf8')
 project=s.PROJECTS.register('alice','synthetic',str(d),xlsx_grant=GRANT)
 s.PROJECTS.select('alice',project)
 with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
 def unexpected(*args):
  raise AssertionError('single authorized KB tool must not invoke planner')
 s.AGENT._planner=unexpected
 http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
 s.PORT=http.server_port
 threading.Thread(target=http.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
   context=browser.new_context();page=context.new_page()
   page.set_default_timeout(5000)
   page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
   errors=[]
   page.on("pageerror",lambda e:errors.append(str(e)))
   page.on('response',lambda r:print(r.status,r.url.split('?')[0]) if r.status>=400 else None)
   page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent')
   try:
    page.fill('#kb-query','预算 合同')
    page.click('#kb-search')
    page.click('#project-confirm')
    result=page.locator('#project-results')
    for phrase in ['budget.xlsx','contract.txt','A1','预算']:expect(result).to_contain_text(phrase)
    other=context.new_page()
    other.add_init_script("""localStorage.setItem('eva.sessions',JSON.stringify([{id:'alice',label:'测试'}]))""")
    other.goto('http://127.0.0.1:'+str(s.PORT)+'/')
    expect(other.locator('#access')).to_be_checked()
    out=page.locator('#outline-list')
    panel=page.locator('#outline-action')
    def click(text):
     panel.get_by_role('button',name=text).click()
    def plan(question):
     page.fill('#outline-question',question)
     page.click('#outline-start')
    plan('帮我弄一下')
    expect(page.locator('#outline-status')).to_contain_text('请补充')
    expect(out).to_be_empty()
    plan('查网页、搜项目并复盘')
    click('跳过此项')
    click('独立继续 · 今日计划')
    click('同意只读今日计划和目标进度')
    click('独立继续 · 项目原文')
    panel.locator('input').fill('预算 合同')
    click('核对本步范围')
    click('同意仅本次读取')
    expect(out).to_contain_text('budget.xlsx')
    expect(out.locator(':scope > li').nth(1)).to_contain_text('今日计划')
    expect(result).to_contain_text('budget.xlsx')
    with other.expect_response('**/api/memory/access') as changed:
     other.click('#access')
    assert changed.value.status==200 and changed.value.json()['memoryAccess'] is False
    expect(result).to_be_empty()
    expect(out).to_be_empty()
    print('revoked via UI, cleared both displays')
    expect(other.locator('#access')).not_to_be_checked()
    with other.expect_response('**/api/memory/access'):
     other.click('#access')
    expect(other.locator('#access')).to_be_checked()
    page.click('#kb-search')
    page.click('#project-confirm')
    expect(result).to_contain_text('budget.xlsx')
    other.evaluate("localStorage.setItem('eva.projectRegistryChanged','test-event')")
    expect(result).to_be_empty()
    print('registry signal cleared KB')
    assert not errors
   finally:
    browser.close()
 finally:
  http.shutdown();http.server_close()
