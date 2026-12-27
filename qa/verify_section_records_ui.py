"""Actual hidden Edge + local workbench, synthetic public HTML and native answer."""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from tests.test_section_records import URL,HTML,TERM,receipt
from source_receipt import digest
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root),EVA_STATIC_SECTION_READ='1',EVA_VISIBLE_LINK_NAVIGATION='0',EVA_EXPLICIT_PUBLIC_JSON='0',EVA_EXPLICIT_PUBLIC_TABLE='0')
    import server as s,public_web as web,origin_reader,background_view
    from ports.web.unknown_native import NativeUnknownPicker,choose_unknown_dialog
    s.initialize();calls=[];disclosures=[]
    web.network=lambda:(1,)
    def read(url,route,guard,explicit_host=None):
        guard();assert url==URL and explicit_host=='www.example.org';calls.append(url);guard();return HTML,receipt(url,HTML)
    origin_reader._read=read
    def unexpected(*a,**k):raise AssertionError('unexpected web search or OCR')
    web.fetch=unexpected;background_view.observe=unexpected
    s.unknown_native=NativeUnknownPicker()
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            context=browser.new_context();page=context.new_page();page.set_default_timeout(10000);errors=[];blocked=[];actions=[]
            def route(r):
                if r.request.url.startswith(origin+'/'):r.continue_()
                else:blocked.append(r.request.url);r.abort()
            context.route('**/*',route);page.on('pageerror',lambda e:errors.append(str(e)))
            def track(req):
                if req.url.endswith('/api/agent/unknown-native'):actions.append(req.post_data_json.get('action'))
            page.on('request',track);page.goto(origin+'/agent')
            page.locator('#unknown-start').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            out=page.locator('#unknown-output')
            def action(name):return lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')==name
            with page.expect_response(action('offer')) as offered:page.click('#unknown-start')
            r=offered.value;assert r.ok and not calls
            req=r.request.post_data_json;assert set(req)=={'session','action'};owner=req['session'];key=r.json()['id']
            def post(data):return page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,**data),headers={'Origin':origin})
            assert post(dict(action='offer',url=URL,term=TERM)).status==409 and post(dict(action='confirm',id=key)).status==409
            def approve(title,text,parent):
                disclosures.append(text);assert not calls and URL in text and 'Install Python' in text
                return True
            with patch('tkinter.simpledialog.askstring',side_effect=[URL,TERM]),patch('tkinter.messagebox.askyesno',side_effect=approve),patch('tkinter.messagebox.showinfo'),patch('tkinter.messagebox.showwarning',side_effect=AssertionError('unexpected rejection')):
                choose_unknown_dialog(s.unknown_native,key,None)
            assert len(disclosures)==1 and calls==[URL]
            expect(out).to_contain_text('h2 Install Python');expect(out).to_contain_text('4:10');expect(out).to_contain_text(digest(HTML.encode()))
            rows=out.locator('blockquote');expect(rows).to_have_count(2)
            expect(rows.nth(0)).to_contain_text('5:1 / The installer needs Python and a local cache.')
            expect(rows.nth(1)).to_contain_text('8:1 / Use the mirror & verify package hashes.')
            assert not any(s in out.inner_text() for s in ('Overview Python','Configuration Python','Hidden Python','secret','Outside the closed section'))
            result=post(dict(action='status',id=key)).json()['result']
            assert result['section_heading']['line']==4 and result['section_total']==2 and result['section_omitted']==2
            assert result['navigation']==[] and result['sources']==[] and not result['claim_proven'] and 'visual' not in result
            field=out.locator('input[type=search]');stale=field.element_handle();before=len(actions)
            field.fill('mirror');expect(rows.nth(0)).to_be_hidden();expect(rows.nth(1)).to_be_visible()
            field.fill('cache');expect(rows.nth(0)).to_be_visible();expect(rows.nth(1)).to_be_hidden()
            assert calls==[URL] and all(a=='status' for a in actions[before:])
            other=context.new_page();other.on('pageerror',lambda e:errors.append(str(e)));other.goto(origin+'/agent')
            other.evaluate("localStorage.setItem('eva.activeSession','section-fixture-other')")
            expect(out).to_be_empty()
            stale.evaluate("e=>{e.value='Python';e.dispatchEvent(new Event('input'))}")
            expect(out).to_be_empty()
            for _ in range(20):
                if post(dict(action='status',id=key)).status==409:break
                page.wait_for_timeout(100)
            else:raise AssertionError('old task not revoked')
            # New owner opens a task, cancels before any native approval; no extra GET.
            other.reload();other.locator('#unknown-start').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            with other.expect_response(action('offer')) as second:other.click('#unknown-start')
            assert second.value.ok
            with other.expect_response(action('cancel')):other.click('#unknown-cancel')
            expect(other.locator('#unknown-output')).to_be_empty();assert calls==[URL] and not errors and not blocked
            print('Real Edge',browser.version,'native exact URL+section approval0 before yes, 1 original GET only; unique h2/source SHA/heading & paragraph line-col, 2 correct p (2 hidden/uncertain omitted), other headings/container excluded, local keyword filters 0 additional origin and no new action beyond status; real cross-tab session switch clears/revokes409 and detached input cannot resurrect; new pending cancel0 read, sources0, no external network/OCR/model, JS errors0')
            browser.close()
    finally:http.shutdown();http.server_close()
