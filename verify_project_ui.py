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
 import server as s,project_port as pp
 from tests.test_project_kb_xlsx import fixture,GRANT
 s.initialize()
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
   page=browser.new_page()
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
    page.on('dialog',lambda dialog:dialog.accept())
    (d/'contract.txt').write_text('合同经过第二次确认，供合成验证。','utf8')
    page.click('#project-refresh')
    expect(page.locator('#index-job-status')).to_contain_text('内容修改',timeout=10000)
    assert not errors
    print(browser.version,'OK')
    expect(page.locator('#project-status')).not_to_contain_text('正在受理')
    expect(page.locator('#project-results')).to_be_empty()
    expect(page.locator('#index-job-status')).to_contain_text('未变 1')
   finally:
    for k in ['project-status','project-results','index-job-status','project-registry-status']:print(k,page.inner_text('#'+k)[:360])
    print(errors)
    browser.close()
 finally:
  http.shutdown();http.server_close()
