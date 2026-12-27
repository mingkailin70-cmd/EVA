from pathlib import Path
import os,tempfile,threading,json,hashlib
from contextlib import closing
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(dir=root) as tmp:
 base=Path(tmp)
 os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
 import server as s
 s.initialize()
 # 只替代规划结果，读项目仍经过真实授权和本机接口。
 s.infer_step=lambda *_:json.dumps(['project.search_passages','plan.review'])
 def unexpected(*args):raise AssertionError('single consented KB must not invoke planner')
 s.AGENT._planner=unexpected
 d=base/'synthetic';d.mkdir()
 a=d/'modified.txt';b=d/'removed.txt';c=d/'replacement.txt'
 a.write_text('budget obsolete-modified-100','utf8')
 b.write_text('budget obsolete-removed-200','utf8')
 c.write_text('budget obsolete-replaced-300','utf8')
 project=s.PROJECTS.register('alice','synthetic',str(d))
 s.PROJECTS.select('alice',project)
 with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
 http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
 threading.Thread(target=http.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
   context=browser.new_context();page=context.new_page()
   page.add_init_script("localStorage.setItem('eva.activeSession','alice')")
   page.set_default_timeout(8000)
   errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
   page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent')
   expect(page.locator('#project-picker option')).to_have_count(1)
   refresh=page.locator('#project-refresh');box=page.locator('#project-results');status=page.locator('#index-job-status')
   expect(refresh).to_be_enabled()
   def search():
    page.fill('#kb-query','budget');page.click('#kb-search')
    expect(page.locator('#project-confirm')).to_be_visible()
    with page.expect_response(lambda r:r.url.endswith('/project-preview') and r.request.post_data_json.get('action')=='confirm') as resp:page.click('#project-confirm')
    assert resp.value.status==200,resp.value.text()
    return resp.value.json()['observations'][0]['data']
   held=[]
   def delay(route):
    if route.request.post_data_json.get('action')!='index_start':
     route.continue_();return
    data=search();assert len(data['items'])==3
    expect(box).to_contain_text('obsolete-modified-100')
    panel=page.locator('#outline-action')
    page.fill('#outline-question','查项目预算并复盘计划')
    page.click('#outline-start')
    panel.locator('input').first.fill('budget')
    panel.get_by_role('button',name='核对本步范围').click()
    panel.get_by_role('button',name='同意仅本次读取').click()
    expect(page.locator('#outline-list')).to_contain_text('obsolete-modified-100')
    held.append(True)
    a.write_text('budget current-modified-101','utf8')
    b.unlink()
    next_file=base/'replace.tmp';next_file.write_text('budget current-replaced-301','utf8');os.replace(next_file,c)
    route.continue_()
   page.route('**/api/projects',delay)
   page.once('dialog',lambda d:d.accept())
   page.click('#project-refresh')
   expect(status).to_contain_text('已完成，索引版本已更新',timeout=20000)
   assert held==[True]
   print('terminal_status',status.inner_text())
   stale='obsolete-' in box.inner_text()
   print('same_page_index_completion_old_results',stale,'pageerrors',errors)
   expect(page.locator('#outline-list')).to_be_empty()
   expect(page.locator('#outline-action')).to_be_empty()
   assert not stale, 'obsolete comparison remains after actual completed refresh'
   page.unroute('**/api/projects',delay)
   data=search()
   assert set(x['quote'] for x in data['items'])=={'budget current-modified-101','budget current-replaced-301'}
   assert all(x['content_sha256']==hashlib.sha256((d/x['file']).read_bytes()).hexdigest() for x in data['items'])
   assert 'obsolete-' not in box.inner_text()
   print('fresh_search_correct',True,'edge',browser.version,'pageerrors',errors)
   assert not errors
   browser.close()
 finally:http.shutdown();http.server_close()
