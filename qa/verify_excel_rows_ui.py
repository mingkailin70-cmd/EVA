import functools,threading
from pathlib import Path
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from playwright.sync_api import sync_playwright,expect
class Quiet(SimpleHTTPRequestHandler):
 def log_message(self,*a):pass
srv=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Quiet,directory=str(Path(__file__).resolve().parents[1]/'web')))
threading.Thread(target=srv.serve_forever,daemon=True).start()
requests=[];errors=[]
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(channel='msedge',headless=True);page=browser.new_page();page.set_default_timeout(5000)
  page.on('pageerror',lambda e:errors.append(str(e)))
  def route(r):
   path=r.request.url;method=r.request.method
   if method=='GET':r.fulfill(json={});return
   x=r.request.post_data_json
   if path.endswith('/api/agent/outline'):r.fulfill(json={'steps':['web.search']})
   elif path.endswith('/api/agent/combined') and x['action']=='prepare':r.fulfill(json={'id':'test-search','query':'synthetic','domain':'docs.python.org','keyword':'Python'})
   elif path.endswith('/api/agent/combined') and x['action']=='preview_export':r.fulfill(json={'review':{'web.excerpt':{'url':'https://docs.python.org/demo','passages':['synthetic']}},'export':{'id':'test-export','nonce':'excel-one-cell','rowsNonce':'excel-rows','pptNonce':'ppt','wordNonce':'word','draft':'synthetic public'}})
   elif path.endswith('/api/agent/research-desk'):
    requests.append(x)
    r.fulfill(json={'state':'saved','application':'ExcelRows','filename':'EVA-synthetic.xlsx','sha256':'fake','rows':2})
   else:r.fulfill(json={})
  page.route('**/api/**',route);page.goto('http://127.0.0.1:%d/agent.html'%srv.server_port)
  page.locator('#outline-question').fill('synthetic request');page.locator('#outline-start').click()
  action=page.locator('#outline-action');inputs=action.locator('input');expect(inputs).to_have_count(3)
  inputs.nth(0).fill('synthetic');inputs.nth(2).fill('Python');action.locator('button').first.click()
  action.get_by_role('button',name='同意仅本次读取').click()
  action.get_by_role('button',name='确认另存为新 Excel 分行表格 副本').click()
  expect(page.locator('#outline-status')).to_contain_text('EVA-synthetic.xlsx')
  assert len(requests)==1 and requests[0]['application']=='ExcelRows' and requests[0]['nonce']=='excel-rows'
  assert set(requests[0])=={'session','action','application','id','nonce'}
  assert not errors,errors
  print('Real headless Edge actual outline: explicit Excel rows selection sends only exact format and one-time nonce; no draft or private content; JS errors=0. Synthetic HTTP only.')
  browser.close()
finally:srv.shutdown();srv.server_close()
