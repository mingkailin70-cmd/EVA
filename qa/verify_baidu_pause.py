"""仅合成百度跳转/验证暂停回执；真实后台Edge本地HTTP，无公网。"""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
    import server as s,public_web as web
    s.initialize()
    calls=[]
    network=(123,)
    web.network=lambda:network
    # 验证实际低层跳转代码不读取Location或自动重发。
    original=web.fetch
    with patch.object(web.http.client,"HTTPSConnection") as conn:
        response=conn.return_value.getresponse.return_value
        response.status=302
        conn.return_value.sock.version.return_value="TLSv1.3"
        conn.return_value.sock.getpeercert.return_value=b"fixture"
        try:
            original(web.ENGINES["百度"]+"fixture",network,lambda:None,[])
        except web.BaiduSearchStopped as exc:
            assert exc.reason=="redirect"
        else:raise AssertionError("redirect not stopped")
        assert conn.call_count==1 and conn.return_value.request.call_count==1
        response.getheader.assert_not_called()
    def fetch(url,route,guard,events):
        guard();calls.append(url)
        if url.startswith(web.ENGINES["Bing"]):
            html="<title>Bing fixture</title>"
        elif "redirect" in url:raise web.BaiduSearchStopped("redirect")
        else:html="<title>百度安全验证</title>"
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
        return html
    web.fetch=fetch
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(5000)
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
            page.goto(origin+'/agent')
            page.locator('#desk-query').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#desk-status')
            for word,message in [('redirect','返回跳转，补检已暂停'),('challenge','疑似验证或不可读页面')]:
                page.fill('#desk-query',word)
                page.click('#desk-next')
                expect(state).to_contain_text(word)
                page.click('#desk-next')
                expect(state).to_contain_text('另向百度')
                with page.expect_response('**/api/agent/research-desk') as response:
                    page.click('#desk-next')
                r=response.value
                assert r.status==422 and r.json()['state']=='paused' and r.json()['sources']==[]
                expect(state).to_contain_text(message)
                req=r.request.post_data_json
                assert page.request.post(origin+'/api/agent/research-desk',data=req,headers={'Origin':origin}).status==409
            assert len(calls)==4
            print("Actual fetch mocked redirect: one request, no Location; isolated Edge redirect and challenge distinct paused messages, sources empty, replay409, no real network.")
            browser.close()
    finally:http.shutdown();http.server_close()
