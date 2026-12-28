"""复用实际工作台和本机选择器；隐藏Edge/Tk，合成原站响应，不公网。"""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
import tkinter as tk
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/'tests'))
from test_grouped_table_headers import DATA,URL,read,check
from source_receipt import digest
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root),EVA_EXPLICIT_PUBLIC_TABLE='1',EVA_PUBLIC_DATA_COMPARE='1')
    print("stage import",flush=True)
    import server as s,public_web as web,origin_reader
    from ports.web.unknown_native import NativeUnknownPicker,choose_unknown_dialog
    print("stage initialize",flush=True)
    s.initialize()
    print("stage initialized",flush=True)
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
    print("stage Tk",flush=True)
    local=tk.Tk();local.withdraw()
    try:
        with sync_playwright() as p:
            print('stage launch',flush=True)
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(7000)
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
            print('stage goto',flush=True)
            page.goto(origin+'/agent')
            page.locator('#unknown-start').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            out=page.locator('#unknown-output')
            def response(action):
                return page.expect_response(lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')==action)
            with response('offer') as initial:
                page.click('#unknown-start')
            r=initial.value;key=r.json()['id'];owner=r.request.post_data_json['session']
            assert calls==[]
            with patch('tkinter.simpledialog.askstring',side_effect=[URL,'table:MLO']),patch('tkinter.messagebox.askyesno',return_value=True) as approve,patch('tkinter.messagebox.showinfo'),patch('tkinter.messagebox.showerror',side_effect=lambda *a,**kw: (_ for _ in ()).throw(AssertionError(repr(a)))),patch('tkinter.messagebox.showwarning',side_effect=lambda *a,**kw: (_ for _ in ()).throw(AssertionError(repr(a)))):
                print('stage choose',flush=True)
                choose_unknown_dialog(s.unknown_native,key,local)
                print('stage chosen',flush=True)
            assert approve.call_count==1 and URL in approve.call_args.args[1]
            assert calls==[URL]
            expect(out).to_contain_text('\u539f\u9875\u8868 2 \u884c 3')
            expect(out).to_contain_text('\u5217 1 Station\uff1aMLO')
            expect(out).to_contain_text('\u5217 2 Air quality (ppm) / CO2\uff1a426.70')
            expect(out).to_contain_text('\u5217 3 Air quality (ppm) / CH4\uff1a1.92')
            expect(out).to_contain_text('\u8868\u5934\u4f4d\u7f6e \u884c 1 \u683c 2 / \u884c 2 \u683c 1')
            expect(out).to_contain_text('\u53cc\u5c42\u8868\u5934\u7ed3\u6784 SHA-256')
            expect(out).not_to_contain_text('MERGED_DECOY')
            response=page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,action='status',id=key),headers={'Origin':origin})
            assert response.status==200,response.text()
            rr=response.json();result=rr.get("result",rr)
            part,=result['passages'];check(part)
            assert result['receipt']['digest']==digest(DATA.encode()) and result['sources']==[] and not result['publisher_independence_verified'] and not result['claim_proven']
            for x in ('header_sha256','header_structure_sha256','sha256'):expect(out).to_contain_text(part[x])
            assert calls==[URL] and not errors
            page.click('#unknown-cancel');expect(out).to_be_empty()
            result_status=page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,action='status',id=key),headers={'Origin':origin})
            assert result_status.status==409 and calls==[URL]
            print('Edge '+browser.version+' actual workbench: merged body table1 rejected; explicit 2-layer header table2 row3, heading paths and body columns 1/2/3 displayed; exact header path/flattened/header structure/row/body SHA verified, one approved synthetic read, zero extra, unknown source, no true independence, cancel 409, JS errors=0.')
            print(__import__('json').dumps(result,ensure_ascii=True,indent=2))
            browser.close()
    finally:
        local.destroy();http.shutdown();http.server_close()
