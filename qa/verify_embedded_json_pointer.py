"""Actual local workbench with one exact JSON Pointer and synthetic native approval."""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
import tkinter as tk
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root));sys.path.insert(0,str(root/'tests'))
from test_embedded_json_pointer import URL,HTML,DATA,TERM,read
from source_receipt import digest
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root),EVA_EXPLICIT_PUBLIC_JSON='1',EVA_EXPLICIT_EMBEDDED_JSON='1',EVA_PUBLIC_DATA_COMPARE='1')
    import server as s,public_web as web,origin_reader
    from ports.web.unknown_native import NativeUnknownPicker,choose_unknown_dialog
    s.initialize()
    calls=[]
    web.network=lambda:1
    def observed(url,route,guard,**kw):
        calls.append(url)
        return read(url,route,guard,**kw)
    origin_reader._read=observed
    web.fetch=lambda *a: (_ for _ in ()).throw(AssertionError("unexpected web call"))
    s.unknown_native=NativeUnknownPicker()
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    local=tk.Tk();local.withdraw()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(7000)
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
            page.goto(origin+'/agent')
            page.locator('#unknown-start').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            out=page.locator('#unknown-output')
            with page.expect_response(lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')=='offer') as initial:
                page.click('#unknown-start')
            r=initial.value;key=r.json()['id'];owner=r.request.post_data_json['session']
            assert calls==[]
            with patch('tkinter.simpledialog.askstring',side_effect=[URL,TERM]) as ask,patch('tkinter.messagebox.askyesno',return_value=True) as approve,patch('tkinter.messagebox.showinfo'):
                choose_unknown_dialog(s.unknown_native,key,local)
            assert 'embed:ID:/pointer' in ask.call_args.args[1]
            assert approve.call_count==1 and URL in approve.call_args.args[1] and 'public-data' in approve.call_args.args[1] and '/stats/0/flow' in approve.call_args.args[1]
            expect(out).to_contain_text('/stats/0/flow [number] 12.50')
            expect(out).to_contain_text('公开静态嵌入JSON')
            expect(out).to_contain_text(digest(HTML.encode()))
            expect(out).to_contain_text(digest(DATA.encode()))
            expect(out).to_contain_text(digest(b"12.50"))
            expect(out).not_to_contain_text('do not read')
            expect(out).not_to_contain_text('must not execute')
            expect(out).not_to_contain_text('明确读取第二份公开数据用于对照')
            expect(out).not_to_contain_text('https://www.iana.org/next')
            assert calls==[URL] and not errors
            page.click('#unknown-cancel');expect(out).to_be_empty()
            result=page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,action='status',id=key),headers={'Origin':origin})
            assert result.status==409
            print('Edge '+browser.version+': actual workbench + hidden Tk synthetic user confirmation, explicit static embedded ID and exact JSON Pointer unknown value, HTML/data/value SHA, unrelated script and link absent, 1 explicit synthetic GET, 0 automated extra, cancel 409, JS errors=0; no real web or model.')
            browser.close()
    finally:
        local.destroy();http.shutdown();http.server_close()
