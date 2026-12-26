"""真实 Edge，合成文件和临时库，脚本规划器。仅手动运行。"""
from pathlib import Path
import os,sys,tempfile,threading,json
from contextlib import closing
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
 base=Path(tmp)
 os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=os.environ.get('EVA_ENGINE_ASSETS',str(root)))
 import server as s
 from tests.test_project_kb_xlsx import fixture,GRANT
 s.initialize()
 s.infer_step=lambda prompt,raw:json.dumps(['plan.review','project.search_passages']) if json.loads(raw)['completed'] else json.dumps(['web.search','project.search_passages','plan.review']) if prompt.endswith('三项') else '[]' if prompt.endswith('帮我弄一下') else json.dumps(['project.search_passages','plan.review'])
 d=base/'synthetic';d.mkdir()
 fixture(d/'budget.xlsx')
 (d/'contract.txt').write_text('合同已经签署，供合成验证。','utf8')
 project=s.PROJECTS.register('alice','synthetic',str(d),xlsx_grant=GRANT)
 s.PROJECTS.select('alice',project)
 d2=base/'second';d2.mkdir();(d2/'different.txt').write_text('第二项目，无预算摘要。','utf8')
 project2=s.PROJECTS.register('alice','second',str(d2))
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
    out=page.locator('#outline-list')
    panel=page.locator('#outline-action')
    page.fill('#outline-question','搜项目并复盘')
    page.click('#outline-start')
    panel.locator('input').fill('预算 合同')
    panel.get_by_role('button',name='核对本步范围').click()
    panel.get_by_role('button',name='同意仅本次读取').click()
    expect(out).to_contain_text('budget.xlsx')
    expect(page.locator('#project-picker option')).to_have_count(2)
    page.select_option('#project-picker',project2)
    with page.expect_response('**/api/projects') as response:
     page.click('#project-select')
    assert response.value.status==200
    expect(page.locator('#project-registry-status')).to_contain_text('second')
    page.wait_for_timeout(400)
    stale='budget.xlsx' in out.inner_text()
    print('same_tab_switch_stale=',stale,'ui_errors=',errors)
    assert not errors
    assert not stale, 'previous project excerpt remains visible after confirmed selection'
    def select(id):
     page.select_option('#project-picker',id)
     page.click('#project-select')
     expect(page.locator('#project-registry-status')).to_contain_text('synthetic' if id==project else 'second')
    def preview():
     page.fill('#outline-question','搜项目并复盘')
     page.click('#outline-start')
     panel.locator('input').fill('预算 合同')
     panel.get_by_role('button',name='核对本步范围').click()
    select(project)
    page.fill('#outline-question','三项')
    page.click('#outline-start')
    panel.get_by_role('button',name='跳过此项').click()
    reordered=[]
    def late_suggestion(route):
     actual=route.fetch()
     assert actual.status==200
     reordered.append(actual.json()['steps'])
     select(project2)
     route.fulfill(response=actual)
    page.route('**/api/agent/outline',late_suggestion)
    with page.expect_response('**/api/agent/outline'):
     panel.get_by_role('button',name='让本地模型建议剩余顺序').click()
    expect(out).to_be_empty()
    assert reordered==[['plan.review','project.search_passages']]
    expect(panel).to_be_empty()
    expect(page.locator('#outline-status')).not_to_contain_text('模型建议')
    page.unroute('**/api/agent/outline',late_suggestion)
    print('late_suggestion_discarded=True')
    select(project);preview()
    panel.get_by_role('button',name='同意仅本次读取').wait_for()
    seen=[]
    def delayed(route):
     body=route.request.post_data_json
     if body.get('action')!='confirm':
      route.continue_();return
     actual=route.fetch()
     assert actual.status==200 and actual.json()['completion']=='registered_project_kb_search'
     assert 'budget.xlsx' in actual.text()
     seen.append(actual.status)
     select(project2)
     route.fulfill(response=actual)
    page.route('**/api/agent/project-preview',delayed)
    panel.get_by_role('button',name='同意仅本次读取').click()
    page.wait_for_timeout(300)
    expect(out).to_be_empty()
    assert seen==[200], seen
    page.unroute('**/api/agent/project-preview',delayed)
    print('delayed_confirm_after_switch_discarded=',True)
    select(project);preview()
    panel.get_by_role('button',name='同意仅本次读取').click()
    expect(out).to_contain_text('budget.xlsx')
    page.once('dialog',lambda d:d.accept())
    page.click('#project-remove')
    expect(page.locator('#project-registry-status')).not_to_contain_text('当前已选择：synthetic')
    expect(out).to_be_empty()
    assert not errors
    print('same_tab_remove_cleared=True')
   finally:
    browser.close()
 finally:
  http.shutdown();http.server_close()
