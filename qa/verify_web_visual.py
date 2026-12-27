"""真实后台Edge工作台 + 真实离线Edge截图/Windows OCR；上游合成，无公网。"""
from pathlib import Path
import os,sys,tempfile,threading,time
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from tests.test_web_visual import HTML,URL
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
    import server as s,public_web as web,background_view,image_ocr
    s.initialize()
    calls=[];observations=[]
    web.network=lambda:1
    def fetch(url,route,guard,events):
        guard();calls.append(url)
        if 'bing.com/search' in url:html='<h2><a href="'+URL+'">fixture</a></h2>'
        elif url==URL:html=HTML
        else:raise AssertionError(url)
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1));return html
    web.fetch=fetch
    screenshot=background_view.screenshot
    def screen(html):
        assert html==HTML
        start=time.monotonic();png=screenshot(html)
        observations.append(dict(screen_ms=round((time.monotonic()-start)*1000),dimensions=image_ocr.png_size(png)))
        return png
    background_view.screenshot=screen
    capture=image_ocr.capture
    def ocr(png):
        start=time.monotonic();r=capture(png)
        observations[-1].update(ocr_ms=round((time.monotonic()-start)*1000),engine=r["engine"])
        return r
    image_ocr.capture=ocr
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(20000)
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+'/agent')
            page.locator('#desk-query').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#desk-status')
            output=page.locator('#desk-output')
            page.fill('#desk-query','测试')
            page.click('#desk-next')
            expect(state).to_contain_text('测试')
            assert not calls and not observations
            page.click('#desk-next')
            expect(output).to_contain_text('fixture')
            assert len(calls)==1 and not observations
            output.locator('input[type=checkbox]').check()
            page.fill('#desk-term','测试')
            page.check('#desk-visual')
            page.click('#desk-next')
            expect(state).to_contain_text('离线后台截图')
            assert len(calls)==1 and not observations
            with page.expect_response('**/api/agent/research-desk',timeout=45000) as response:
                page.click('#desk-next')
            r=response.value;assert r.ok
            data=r.json();page_data=data["pages"][0];visual=page_data["visual"]
            assert page_data["passages"]==[] and data["sources"]==[] and not data.get("draft")
            assert visual["state"]=="visual_observed" and visual["sources"]==[] and visual["trust"]=="visual_unreviewed"
            assert visual["body_sha256"]==page_data["evidence"]["body_sha256"]
            assert page_data["evidence"]["excerpt_sha256"]==[]
            expect(output).to_contain_text('后台同页OCR辅助')
            expect(output).to_contain_text('不作为正文或可信引用')
            assert len(calls)==2 and len(observations)==1 and not errors
            print("Edge workbench 0 requests preview; 1 synthetic search and 1 exact selected page; static paragraph miss; real offline screenshot+Windows OCR",observations,visual["lines"],"sources=0, no draft, JS errors=0")
            browser.close()
    finally:http.shutdown();http.server_close()
