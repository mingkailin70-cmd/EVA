"""Actual hidden Edge + local workbench, synthetic native approval and origin only."""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from tests.test_explicit_json_records import URL,HOST,BODY,response
from source_receipt import digest
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root),EVA_EXPLICIT_PUBLIC_JSON='1')
    import server as s,public_web as web,origin_reader,background_view
    from ports.web.unknown_native import NativeUnknownPicker,choose_unknown_dialog
    s.initialize();calls=[];disclosures=[]
    web.network=lambda:(1,)
    def read(url,route,guard,explicit_host=None,json_records=False):
        guard();assert url==URL and explicit_host==HOST and json_records is True
        calls.append(url);result=response();guard();return result
    origin_reader._read=read
    def unexpected(*a,**k):raise AssertionError('unexpected external read, search or rendering')
    web.fetch=unexpected;background_view.observe=unexpected
    s.unknown_native=NativeUnknownPicker()
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(10000);errors=[];blocked=[]
            def route(r):
                if r.request.url.startswith(origin+'/'):r.continue_()
                else:blocked.append(r.request.url);r.abort()
            page.route('**/*',route);page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(origin+'/agent')
            page.locator('#unknown-start').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#unknown-state');out=page.locator('#unknown-output')
            with page.expect_response(lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')=='offer') as opened:
                page.click('#unknown-start')
            r=opened.value;assert r.ok and not calls
            req=r.request.post_data_json;assert set(req)=={'session','action'};owner=req['session'];key=r.json()['id']
            def post(data):return page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,**data),headers={'Origin':origin})
            assert post(dict(action='offer',json_records=True,url=URL)).status==409
            assert post(dict(action='confirm',id=key)).status==409
            assert not calls
            def approve(title,text,parent):
                disclosures.append(text);assert not calls
                return True
            # The production native dialog callbacks are actual; UI answers are only fixture mocks.
            with patch('tkinter.simpledialog.askstring',side_effect=[URL,'Python']),patch('tkinter.messagebox.askyesno',side_effect=approve),patch('tkinter.messagebox.showinfo'),patch('tkinter.messagebox.showwarning',side_effect=AssertionError('unexpected rejection')):
                choose_unknown_dialog(s.unknown_native,key,None)
            assert calls==[URL] and len(disclosures)==2
            assert URL in disclosures[1] and 'Python' in disclosures[1] and 'JSON' in disclosures[1] and 'SHA-256' in disclosures[1]
            expect(out).to_contain_text('/modules/0/title')
            expect(out).to_contain_text('/modules/0/x~1y~0z')
            expect(out).to_contain_text('Python <b>training</b>')
            expect(out).to_contain_text(digest(BODY.encode()))
            assert out.locator('b').count()==0 and out.locator('a').count()==0 and out.locator('button').count()==0
            result=post(dict(action='status',id=key)).json()['result']
            assert result['data_observation']=='json_scalar_fields' and result['sources']==[] and result['navigation']==[]
            assert not result['claim_proven'] and not result['publisher_independence_verified'] and 'visual' not in result
            page.click('#unknown-cancel');expect(out).to_be_empty()
            assert post(dict(action='status',id=key)).status==409 and calls==[URL]
            assert not errors and not blocked
            print('Real Edge',browser.version,'opaque offer/status/cancel, native JSON opt-in and exact final approval (fixture dialogs) 0 source before approval, 1 synthetic origin, JSON Pointer+type+SHA displayed, markup and URL literal no link, cancellation 409, sources=0, no model/no network beyond loopback, JS errors=0')
            browser.close()
    finally:http.shutdown();http.server_close()
