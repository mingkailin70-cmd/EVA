import functools,threading
from pathlib import Path
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from playwright.sync_api import sync_playwright,expect
class Quiet(SimpleHTTPRequestHandler):
 def log_message(self,*a):pass
srv=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Quiet,directory=str(Path(__file__).resolve().parents[1]/'web')))
threading.Thread(target=srv.serve_forever,daemon=True).start()
state={'state':'await_local_write','writes':0};requests=[];errors=[]
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(channel='msedge',headless=True);page=browser.new_page()
  page.on('pageerror',lambda e:errors.append(str(e)))
  def route(r):
   if r.request.url.endswith('/api/agent/combined'):r.fulfill(json={'nativePreview':True,'nativeWrite':True});return
   if not r.request.url.endswith('/api/agent/native-preview'):r.fulfill(json={});return
   x=r.request.post_data_json;requests.append(x);action=x['action']
   if action=='confirm':r.fulfill(json={'state':'await_native','id':'synthetic-task','writes':0})
   elif action=='status':r.fulfill(json=state)
   elif action=='cancel':r.fulfill(json={'state':'cancelled','writes':state['writes']})
   else:raise AssertionError(action)
  page.route('**/api/**',route);page.goto('http://127.0.0.1:%d/agent.html'%srv.server_port)
  page.locator('#native-start').click()
  expect(page.locator('#native-state')).to_contain_text('等待本机明确确认',timeout=5000)
  state.update(state='writing',writes=None)
  expect(page.locator('#native-state')).to_contain_text('正在核对并写回',timeout=5000)
  page.locator('#native-cancel').click()
  expect(page.locator('#native-state')).to_contain_text('已提交的变更无法撤回')
  state.update(state='read_back',writes=1);page.locator('#native-start').click()
  expect(page.locator('#native-state')).to_contain_text('已写入一次并读回核对',timeout=5000)
  # 另一页先换会话，旧的任务申请后返回，必须只撤销，不轮询或展示。
  held=[]
  def delay(r):
   if r.request.post_data_json['action']=='confirm':held.append(r)
   else:r.fallback()
  page.route('**/api/agent/native-preview',delay)
  page.locator('#native-start').click()
  for _ in range(30):
   if held:break
   page.wait_for_timeout(50)
  assert held
  page.evaluate("window.dispatchEvent(new StorageEvent('storage',{key:'eva.activeSession'}))")
  held[0].fulfill(json={'state':'await_native','id':'late','writes':0})
  expect(page.locator('#native-state')).to_contain_text('原申请已失效')
  page.wait_for_timeout(250)
  assert [x['action'] for x in requests if x.get('id')=='late']==['cancel']
  assert not errors,errors
  assert all(set(x)<= {'action','session','id'} and x['action'] in ('confirm','status','cancel') for x in requests)
  print('Real headless Edge synthetic HTTP: awaiting explicit local review; cancellation after submit is unknown; readback status; browser never passes text/window/write action; JS errors=0.')
  browser.close()
finally:srv.shutdown();srv.server_close()
