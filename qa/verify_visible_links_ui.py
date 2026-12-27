"""Actual hidden Edge and loopback, synthetic original-page transport and native answers."""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from tests.test_visible_links import URL,NEXT,HTML,NEXT_HTML,receipt
from source_receipt import digest
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root),EVA_VISIBLE_LINK_NAVIGATION='1',EVA_EXPLICIT_PUBLIC_JSON='0',EVA_EXPLICIT_PUBLIC_TABLE='0')
    import server as s,public_web as web,origin_reader,background_view
    from ports.web.unknown_native import NativeUnknownPicker,choose_unknown_dialog
    s.initialize();calls=[];disclosures=[]
    web.network=lambda:(1,)
    def read(url,route,guard,explicit_host=None):
        guard();assert url in (URL,NEXT) and explicit_host=='www.example.org'
        calls.append(url);html=HTML if url==URL else NEXT_HTML;guard();return html,receipt(url,html)
    origin_reader._read=read
    def unexpected(*a,**k):raise AssertionError('unexpected web search or rendering')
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
            out=page.locator('#unknown-output')
            def action(name):return lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')==name
            with page.expect_response(action('offer')) as opened:page.click('#unknown-start')
            r=opened.value;assert r.ok and not calls
            req=r.request.post_data_json;assert set(req)=={'session','action'};owner=req['session'];key=r.json()['id']
            def post(data):return page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,**data),headers={'Origin':origin})
            def approve_initial(title,text,parent):
                disclosures.append(text);assert not calls and URL in text
                return True
            with patch('tkinter.simpledialog.askstring',side_effect=[URL,'Python']),patch('tkinter.messagebox.askyesno',side_effect=approve_initial),patch('tkinter.messagebox.showinfo'),patch('tkinter.messagebox.showwarning',side_effect=AssertionError('unexpected rejection')):
                choose_unknown_dialog(s.unknown_native,key,None)
            assert calls==[URL]
            expect(out).to_contain_text('Read next / '+NEXT)
            expect(out).to_contain_text('Public other / https://www.example.org/other.html')
            assert not any(s in out.inner_text() for s in ('/hidden','/login','/account','/api/','/only-hidden','/image-only','other.org/page'))
            assert out.locator('a').count()==0
            first=post(dict(action='status',id=key)).json()['result']
            assert first['navigation_scope']=='static_anchor_text' and first['sources']==[]
            assert first['navigation_details'][0]['title_sha256']==digest(b'Read next')
            assert post(dict(action='offer_navigation',id=key,index=0,url='https://www.example.org/other.html')).status==409
            with page.expect_response(action('offer_navigation')) as offered:out.get_by_role('button',name='Read next / '+NEXT).click()
            r=offered.value;assert r.ok and calls==[URL]
            req=r.request.post_data_json;assert set(req)=={'session','action','id','index'} and req['index']==0
            new=r.json()['id'];assert new!=key and s.unknown_native.selected_url(new)==NEXT
            assert post(dict(action='status',id=key)).status==409
            assert post(dict(action='confirm',id=new)).status==409
            def approve_next(title,text,parent):
                disclosures.append(text);assert calls==[URL] and all(w in text for w in (NEXT,URL,'Read next',digest(HTML.encode()),digest(b'Read next')))
                return True
            with patch('tkinter.simpledialog.askstring',return_value='Python') as ask,patch('tkinter.messagebox.askyesno',side_effect=approve_next),patch('tkinter.messagebox.showinfo'),patch('tkinter.messagebox.showwarning',side_effect=AssertionError('unexpected rejection')):
                choose_unknown_dialog(s.unknown_native,new,None)
            assert ask.call_count==1 and calls==[URL,NEXT] and len(disclosures)==2
            expect(out).to_contain_text('Python next independently confirmed content')
            expect(out).to_contain_text(digest(NEXT_HTML.encode()))
            expect(out).to_contain_text(digest(HTML.encode()))
            result=post(dict(action='status',id=new)).json()['result']
            assert result['navigation_parent']==first['navigation_details'][0] and result['receipt']['url']==NEXT
            assert result['navigation']==[] and result['sources']==[] and not result['claim_proven']
            with page.expect_response(action('cancel')):page.click('#unknown-cancel')
            expect(out).to_be_empty();assert post(dict(action='status',id=new)).status==409
            assert calls==[URL,NEXT] and not errors and not blocked
            print('Real Edge',browser.version,'parent native approval0 reads before yes, one original, 2 static anchor titles only (hidden/sensitive/cross origin/query refused), opaque new selection0 extra reads, independent destination native approval+parent SHA disclosure, one destination read, exact source chain and cancellation409, sources0, JS errors0, no external network/model')
            browser.close()
    finally:http.shutdown();http.server_close()
