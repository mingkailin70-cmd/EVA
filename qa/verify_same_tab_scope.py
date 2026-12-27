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
 os.environ['EVA_OFFICE_COPY_DIR']=tmp
 import server as s, public_web as web
 def replay(url,network,guard,events):
  guard()
  html=('<h2><a href="https://docs.python.org/demo">Python reference</a></h2>'
        if url.startswith(web.ENGINES['Bing']) else '<title>Demo</title><p>Python reference sample document for local testing.</p>')
  events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
  return html
 web.network=lambda:1
 web.fetch=replay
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
     # 等登记请求及界面更新完毕，防止旧状态文本提前满足断言。
     expect(page.locator('#project-select')).to_be_enabled()
     page.select_option('#project-picker',id)
     with page.expect_response(lambda r:r.url.endswith('/api/projects') and r.request.post_data_json.get('action')=='select') as selected:
      page.click('#project-select')
     assert selected.value.status==200
     expect(page.locator('#project-select')).to_be_enabled()
     expect(page.locator('#project-registry-status')).to_contain_text('synthetic' if id==project else 'second')
    def preview():
     page.fill('#outline-question','搜项目并复盘')
     page.click('#outline-start')
     panel.locator('input').fill('预算 合同')
     panel.get_by_role('button',name='核对本步范围').click()
    # 在切换请求到达后端前创建任务，覆盖成功、拒绝、提交后丢响应三条路径。
    for mode in ('reject','lost','success'):
     select(project)
     # 每轮单独保存票据，迟到的浏览器回调不能改写下一轮。
     held=[]
     def switch(route, *, mode=mode, held=held):
      if route.request.post_data_json.get('action')!='select':
       route.continue_()
       return
      page.fill('#outline-question','三项')
      page.click('#outline-start')
      panel.locator('input').first.fill('Python')
      panel.locator('input').last.fill('Python')
      panel.get_by_role('button',name='核对本步范围').click()
      with page.expect_response(lambda r:r.url.endswith('/combined') and r.request.method=='POST' and r.request.post_data_json['action']=='preview_export') as source:
       panel.get_by_role('button',name='同意仅本次读取').click()
      assert source.value.json().get('export'),source.value.json()
      ticket=source.value.json()['export']
      session=source.value.request.post_data_json['session']
      held.append(dict(action='save',session=session,application='Excel',id=ticket['id'],nonce=ticket['nonce']))
      panel.locator('input').fill('预算 合同')
      panel.get_by_role('button',name='核对本步范围').click()
      panel.get_by_role('button',name='同意仅本次读取').click()
      expect(out).to_contain_text('budget.xlsx')
      if mode=='reject':
       route.fulfill(status=503,json={'error':'test'})
      elif mode=='lost':
       assert route.fetch().status==200
       route.abort()
      else:
       route.continue_()
     page.route('**/api/projects',switch)
     page.select_option('#project-picker',project2)
     with page.expect_response(lambda r:r.url.endswith('/research-desk') and r.request.post_data_json.get('action')=='cancel') as cancelled:
      page.click('#project-select')
     assert cancelled.value.status==200
     expect(out).to_be_empty()
     expect(panel).to_be_empty()
     page.unroute('**/api/projects',switch)
     assert len(held)==1 and held[0]['id'] not in s.research_desk.jobs
     origin='http://127.0.0.1:'+str(s.PORT)
     retry=page.request.post(origin+'/api/agent/research-desk',data=held[0],headers={'Origin':origin})
     assert retry.status==409 and not list(base.glob('EVA-*.xlsx'))
     print(mode,'late project cleared, export cancelled, replay rejected')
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
