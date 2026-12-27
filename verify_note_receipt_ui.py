import functools,threading,json
from pathlib import Path
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from playwright.sync_api import sync_playwright,expect
class Quiet(SimpleHTTPRequestHandler):
 def log_message(self,*a):pass
srv=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Quiet,directory=str(Path(__file__).resolve().parent/'web')))
threading.Thread(target=srv.serve_forever,daemon=True).start()
held=[];requests=[];notes=0;errors=[]
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(channel='msedge',headless=True)
  page=browser.new_page()
  page.on('pageerror',lambda e:errors.append(str(e)))
  def route(r):
   global notes
   path=r.request.url
   if not path.endswith('/api/agent/research'):
    r.fulfill(json={});return
   x=r.request.post_data_json;requests.append(x);action=x.get('action')
   if action=='prepare':r.fulfill(json={'id':'search-'+x['query'],'engine':x['engine'],'query':x['query']})
   elif action=='confirm':r.fulfill(json={'evidence':[],'hits':[],'notices':[],'draft':'synthetic'})
   elif action=='note':
    notes+=1
    if notes==1:held.append(r)
    else:r.fulfill(json={'state':'read_back','receipt':'new-receipt'})
   elif action=='undo':r.fulfill(json={'state':'undone'})
   else:r.fulfill(json={'state':'cancelled'})
  page.route('**/api/**',route)
  page.goto('http://127.0.0.1:%d/agent.html'%srv.server_port)
  def search(term):
   page.locator('#terms').fill(term);page.locator('#prepare').click();expect(page.locator('#send-web')).to_be_visible()
   page.locator('#send-web').click();expect(page.locator('#note-preview')).to_be_visible()
  search('old search');page.locator('#write-note').click();page.wait_for_function('document.getElementById("write-note").disabled')
  # Actual late fetch reply after a new question clears old generation.
  page.wait_for_timeout(150);assert len(held)==1
  page.locator('#terms').fill('new search');held[0].fulfill(json={'state':'read_back','receipt':'old-receipt'})
  page.wait_for_timeout(150);assert page.evaluate('noteReceipt') is None
  expect(page.locator('#undo-note')).to_be_hidden()
  search('new search');page.locator('#write-note').click();expect(page.locator('#undo-note')).to_be_visible()
  assert page.evaluate('noteReceipt')=='new-receipt'
  page.locator('#undo-note').click();expect(page.locator('#undo-note')).to_be_hidden()
  undo=[x for x in requests if x['action']=='undo'];assert len(undo)==1 and undo[0]['receipt']=='new-receipt' and 'id' not in undo[0]
  assert not errors, errors
  print('Real headless Edge: old late receipt discarded; new receipt forwarded exactly, no search id; undo hidden after result; JS errors=0. Synthetic HTTP only.')
  browser.close()
finally:srv.shutdown();srv.server_close()
