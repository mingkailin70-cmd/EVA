from pathlib import Path
import os,sys,tempfile,threading
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
 base=Path(tmp)
 os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
 import server as s,public_web as web
 s.initialize()
 calls=[]
 web.network=lambda:1
 def fetch(url,route,guard,events):
  guard();calls.append(url)
  html="<title>Fixture</title><p>Python documentation matching text from synthetic page.</p>"
  events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
  guard();return html
 web.fetch=fetch
 http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
 threading.Thread(target=http.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
   page=browser.new_page(); page.set_default_timeout(5000)
   errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
   page.goto('http://127.0.0.1:'+str(s.PORT)+'/agent')
   page.locator('#direct-url').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
   url='https://docs.python.org/3/tutorial/index.html'
   page.fill('#direct-url',url);page.fill('#direct-term','Python');page.click('#direct-next')
   expect(page.locator('#direct-state')).to_contain_text(url)
   assert calls==[]
   page.click('#direct-next')
   expect(page.locator('#direct-output')).to_contain_text('Python documentation')
   assert calls==[url] and not errors
   print("Edge URL preview 0 network; confirm 1 exact URL; matches displayed; 0 JS errors")
   browser.close()
 finally:http.shutdown()
