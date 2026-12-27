from pathlib import Path
import os,tempfile,threading,json,hashlib
from contextlib import closing
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(dir=root) as tmp, tempfile.TemporaryDirectory(prefix='eva-report-output-') as folder:
 dest=Path(folder)
 os.environ['EVA_KB_EXCERPT_DIR']=folder
 base=Path(tmp);os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
 import server as s
 s.initialize();s.infer_step=lambda *_:json.dumps(['project.search_passages'])
 def unexpected(*args):raise AssertionError('single consented KB must not invoke planner')
 s.AGENT._planner=unexpected
 d=base/'synthetic';d.mkdir()
 a=d/'approved-a.txt';b=d/'approved-b.md';c=d/'another-day.txt'
 texts={a.name:'2026-12-26|决策|预算|100元',b.name:'其他资料不可输出',c.name:'2026-12-27|决策|预算|300元'}
 for name,text in texts.items():(d/name).write_text(text,'utf8')
 project=s.PROJECTS.register('alice','synthetic',str(d));s.PROJECTS.select('alice',project)
 d2=base/'second';d2.mkdir();(d2/'different.txt').write_text('另一个项目','utf8');project2=s.PROJECTS.register('alice','second',str(d2))
 with closing(s.connect()) as db,db:db.execute("insert into memory_access(session) values('alice')")
 http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
 threading.Thread(target=http.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
   page=browser.new_context().new_page();page.add_init_script("localStorage.setItem('eva.activeSession','alice')");page.set_default_timeout(7000)
   errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
   page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent');expect(page.locator('#project-picker option')).to_have_count(2)
   out=page.locator('#outline-list');panel=page.locator('#outline-action');box=page.locator('#project-results')
   q='预算 100'
   def confirm_data(action):
    with page.expect_response(lambda r:r.url.endswith('/project-preview') and r.request.post_data_json.get('action')=='confirm') as resp:action()
    assert resp.value.status==200,resp.value.text()
    return resp.value.json()['observations'][0]['data']
   page.fill('#outline-question',q);page.click('#outline-start')
   panel.locator('input').fill(q);panel.get_by_role('button',name='核对本步范围').click()
   unified=confirm_data(lambda:panel.get_by_role('button',name='同意仅本次读取').click())
   import zipfile
   out.locator('fieldset input').check()
   def submit(label):
    with page.expect_response('**/api/agent/project-preview') as result:
     out.get_by_role('button',name=label).click()
    return result.value
   preview=submit("预览 DOCX 保存范围")
   assert preview.ok and not list(dest.iterdir()),preview.text()
   assert set(preview.request.post_data_json)=={'action','session','offer','refs'}
   req=preview.request.post_data_json
   origin='http://127.0.0.1:'+str(s.PORT)
   def replay(data):
    return page.request.post(preview.url,data=data,headers={'Origin':origin}).status
   assert replay(dict(req,session='bob'))==409
   assert replay(dict(req,path='elsewhere'))==409
   write=dict(action='excerpt_confirm',session='alice',offer=req['offer'],token=preview.json()['token'])
   assert submit("放弃摘录").ok
   assert replay(write)==409 and not list(dest.iterdir())
   page.fill('#outline-question',q+' ');page.click('#outline-start')
   panel.locator('input').fill(q);panel.get_by_role('button',name='核对本步范围').click()
   unified=confirm_data(lambda:panel.get_by_role('button',name='同意仅本次读取').click())
   out.locator('fieldset input').check()
   second=submit("预览 DOCX 保存范围")
   assert second.ok and not list(dest.iterdir())
   saved=submit("确认保存一次 DOCX 副本")
   assert saved.ok and saved.json()['state']=='saved',saved.text()
   expect(out).to_contain_text('已保存并回读')
   assert replay(saved.request.post_data_json)==409
   target=dest/saved.json()['filename']
   assert list(dest.iterdir())==[target]
   assert hashlib.sha256(target.read_bytes()).hexdigest()==saved.json()['sha256']
   with zipfile.ZipFile(target) as z:
    xml=z.read('word/document.xml').decode()
    assert texts[a.name] in xml and texts[b.name] not in xml and texts[c.name] not in xml
    assert unified['items'][0]['ref'] in xml
   assert a.read_text('utf8')==texts[a.name] and not errors
   print('Edge',browser.version,'preview 0 writes, path and owner denied, one offline DOCX verified, replay denied, source unchanged')
   browser.close()
 finally:http.shutdown();http.server_close()
