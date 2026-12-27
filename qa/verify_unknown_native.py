"""真实后台Edge + 隐藏Tk宿主，合成确认与原站回执，不抢前景、不公网。"""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
import tkinter as tk
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
    import server as s,public_web as web,origin_reader
    from ports.web.unknown_native import NativeUnknownPicker,choose_unknown_dialog
    s.initialize()
    calls=[]
    web.network=lambda:1
    def read(url,route,guard,explicit_host=None):
        guard();calls.append(url)
        html="<title>Fixture</title><p>Python unknown public fixture matching content.</p>"
        r=web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1,"article")
        r.update(trust="origin_tls",redirects=0,peer="8.8.8.8")
        guard();return html,r
    origin_reader._read=read
    web.fetch=lambda *a: (_ for _ in ()).throw(AssertionError("unexpected web call"))
    s.unknown_native=NativeUnknownPicker()
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    local=tk.Tk();local.withdraw()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            context=browser.new_context()
            page=context.new_page();page.set_default_timeout(7000)
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
            page.goto(origin+'/agent')
            page.locator('#unknown-start').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#unknown-state')
            def start():
                with page.expect_response(lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')=='offer') as response:
                    page.click('#unknown-start')
                r=response.value;assert r.ok
                expect(state).to_contain_text('手动打开')
                req=r.request.post_data_json
                assert set(req)=={'session','action'}
                return r.json()['id'],req['session']
            def post(body):
                return page.request.post(origin+'/api/agent/unknown-native',data=body,headers={'Origin':origin})
            key,owner=start()
            assert calls==[]
            assert post(dict(session=owner,action='offer',url='https://bad.org')).status==409
            assert post(dict(session=owner,action='confirm',id=key)).status==409
            assert post(dict(session='other',action='status',id=key)).status==409
            disclosures=[]
            def approve(title,text,parent):
                disclosures.append(text);assert calls==[]
                return True
            with patch('tkinter.simpledialog.askstring',side_effect=['https://www.example.org/a','Python']),patch('tkinter.messagebox.askyesno',side_effect=approve),patch('tkinter.messagebox.showinfo'):
                choose_unknown_dialog(s.unknown_native,key,local)
            assert calls==['https://www.example.org/a']
            assert all(word in disclosures[0] for word in ('https://www.example.org/a','Python','Google Public DNS','公网 IPv4','未知发布方'))
            expect(state).to_contain_text('非可信引用')
            expect(page.locator('#unknown-output')).to_contain_text('Python unknown public fixture')
            other=context.new_page()
            other.goto(origin+'/agent')
            other.evaluate("localStorage.setItem('eva.activeSession','fixture-switch')")
            expect(state).to_contain_text('会话已切换')
            expect(page.locator('#unknown-output')).to_be_empty()
            for _ in range(20):
                if post(dict(session=owner,action='status',id=key)).status==409:break
                page.wait_for_timeout(100)
            else:raise AssertionError("session cancellation")
            other.close()
            key,owner=start()
            page.click('#unknown-cancel');expect(state).to_contain_text('清空')
            assert post(dict(session=owner,action='status',id=key)).status==409
            key,owner=start()
            page.goto(origin+'/')  # actual pagehide, not simulated UI callback
            for _ in range(20):
                if post(dict(session=owner,action='status',id=key)).status==409:break
                page.wait_for_timeout(100)
            else:raise AssertionError("navigation cancellation")
            assert len(calls)==1
            print('Edge opaque offer/status/cancel only; hidden Tk synthetic manual dialogs show exact URL/term/network disclosure before one synthetic origin, unknown nontrusted result, cancel and real pagehide revoke, no extra network or model.')
            browser.close()
    finally:
        local.destroy();http.shutdown();http.server_close()
