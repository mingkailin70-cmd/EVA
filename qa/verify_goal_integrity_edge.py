from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import os,threading,json
from playwright.sync_api import sync_playwright,expect

with TemporaryDirectory(dir=Path.cwd()) as tmp:
  t=Path(tmp)
  os.environ.update(EVA_DB=str(t/'main.db'),EVA_PROJECT_DB=str(t/'registry.db'),
                   EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(Path.cwd()))
  import server as s
  s.initialize()
  s.infer_step=lambda *_:json.dumps(['plan.review'])
  with closing(s.connect()) as db,db:
    db.execute("INSERT INTO memory_access(session) VALUES('fixture-a')")
    for gid,total in ((1,2),(2,1)):
      db.execute("INSERT INTO goals(id,title,total) VALUES(?,?,?)",(gid,f'SYNTHETIC_GOAL_{gid}',total))
      eid=db.execute("INSERT INTO entries(kind,content,done) VALUES('task',?,1)",(f'SYNTHETIC_TASK_{gid}',)).lastrowid
      db.execute("INSERT INTO goal_steps VALUES(?,?)",(gid,eid))
    before={table:[tuple(r) for r in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]
            for table in ('entries','goals','goal_steps')}
  http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
  s.PORT=http.server_port
  threading.Thread(target=http.serve_forever,daemon=True).start()
  try:
    with sync_playwright() as p:
      browser=p.chromium.launch(channel='msedge',chromium_sandbox=True,headless=True)
      page=browser.new_page()
      page.set_default_timeout(10000)
      page.add_init_script("localStorage.setItem('eva.activeSession','fixture-a')")
      errors=[]
      page.on('pageerror',lambda e:errors.append(str(e)))
      page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent')
      page.fill('#outline-question','fixture-plan-only')
      page.click('#outline-start')
      with page.expect_response(lambda r:r.url.endswith('/api/plan-tools') and r.request.method=='POST') as event:
        page.locator('#outline-action').get_by_role('button',name='\u540c\u610f\u53ea\u8bfb\u4eca\u65e5\u8ba1\u5212\u548c\u76ee\u6807\u8fdb\u5ea6').click()
      result=event.value.json()
      assert event.value.status==200 and result['writes']==0,result
      note=result['note']
      assert '\u5f85\u6838' in note and 'SYNTHETIC_GOAL_1' not in note
      assert 'SYNTHETIC_GOAL_2' in note
      assert not any(x.startswith('\u5168\u90e8\u5b8c\u6210') for x in note.splitlines())
      expect(page.locator('#outline-list')).to_contain_text('\u5f85\u6838')
      expect(page.locator('#outline-list')).to_contain_text('SYNTHETIC_GOAL_2')
      bad=page.evaluate("""async()=>{let r=await fetch('/api/plan-tools',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:'fixture-b',action:'review'})});return r.status}""")
      assert bad==409
      with closing(s.connect()) as db:
        assert before=={table:[tuple(r) for r in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                        for table in before}
      assert not errors,errors
      print('real Edge',browser.version,'plan.review HTTP200 missing one goal link warning visible; healthy goal retained, no global completion; ungranted 409; all three source tables unchanged; JS errors:',errors)
      browser.close()
  finally:
    http.shutdown()
    http.server_close()
