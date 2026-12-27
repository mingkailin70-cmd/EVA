"""实际后台Edge与隔离HTTP合成两轮发现；无公网无模型。"""
from pathlib import Path
import os,sys,tempfile,threading
from urllib.parse import parse_qs,urlsplit
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from tests.test_web_followup import A,B
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
    import server as s,public_web as web
    s.initialize()
    calls=[]
    web.network=lambda:1
    def fetch(url,route,guard,events):
        guard();calls.append(url)
        if 'bing.com/search' in url:
            q=parse_qs(urlsplit(url).query)['q'][0]
            hits=[A] if q=="first guide" else [A,B]
            html="<title>Fixture</title>"+''.join(f'<h2><a href="{u}">Python fixture</a></h2>' for u in hits)
        else:html=f"<title>Fixture</title><p>Python public guide matching this source reference at {url}.</p>"
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1));return html
    web.fetch=fetch
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(10000)
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+'/agent')
            page.locator('#desk-query').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#desk-status');output=page.locator('#desk-output')
            def click(selector):
                with page.expect_response('**/api/agent/research-desk') as res:page.click(selector)
                return res.value
            page.fill('#desk-query','first guide')
            r=click('#desk-next');assert r.ok and not calls
            r=click('#desk-next');assert r.ok and len(calls)==1
            first=r.json()['hits'][0];req=r.request.post_data_json
            expect(output).to_contain_text('first guide')
            page.fill('#desk-more-query','second guide')
            r=click('#desk-more-preview');assert r.ok and len(calls)==1
            expect(state).to_contain_text('second guide')
            expect(output).to_contain_text(A)
            r=click('#desk-next');assert r.ok and len(calls)==2
            data=r.json();assert len(data['hits'])==2 and data['hits'][0]['id']==first['id']
            assert data['hits'][0]['seen_queries']==['first guide','second guide']
            expect(output).to_contain_text('first guide')
            expect(output).to_contain_text('second guide')
            assert not page.locator('#desk-more').is_visible()
            body=dict(action='followup_prepare',id=req['id'],session=req['session'],query='third guide')
            assert page.request.post(origin+'/api/agent/research-desk',data=body,headers={'Origin':origin}).status==409
            assert len(calls)==2
            for item in output.locator('input[type=checkbox]').all():item.check()
            page.fill('#desk-term','Python')
            r=click('#desk-next');assert r.ok and len(calls)==2
            r=click('#desk-next');assert r.ok and len(calls)==4
            data=r.json()
            assert [p['evidence']['query'] for p in data['pages']]==['first guide','second guide']
            assert data['sources']==[] and not errors
            print("Edge product: first preview0, first Bing1, second preview0/retains first, second Bing1, duplicate URL stable ID and both query traces, third rejected409, source selection0, separately read both pages, exact per-query receipt bindings, sources0, JS errors0")
            browser.close()
    finally:http.shutdown();http.server_close()
