"""复用实际工作台和本机选择器；隐藏Edge/Tk，合成原站响应，不公网。"""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
import tkinter as tk
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/'tests'))
from test_table_column_interval import DATA,URL1,URL2,read,check_result
from source_receipt import digest
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root),EVA_EXPLICIT_PUBLIC_TABLE='1',EVA_PUBLIC_DATA_COMPARE='1')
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
            def response(action):
                return page.expect_response(lambda r:r.url.endswith('/api/agent/unknown-native') and r.request.post_data_json.get('action')==action)
            with response('offer') as initial:
                page.click('#unknown-start')
            r=initial.value;key=r.json()['id'];owner=r.request.post_data_json['session']
            assert calls==[]
            with patch('tkinter.simpledialog.askstring',side_effect=[URL1,'table:CO2']),patch('tkinter.messagebox.askyesno',return_value=True) as approve,patch('tkinter.messagebox.showinfo'):
                choose_unknown_dialog(s.unknown_native,key,local)
            assert approve.call_count==1 and URL1 in approve.call_args.args[1]
            assert calls==[URL1]
            btn=out.get_by_role('button',name='明确读取第二份公开数据用于对照')
            with response('offer_data_second') as second:
                btn.click()
            assert second.value.json()['id']==key and calls==[URL1]
            with patch('tkinter.simpledialog.askstring',side_effect=[URL2,'table:CO2']),patch('tkinter.messagebox.askyesno',return_value=True) as approve,patch('tkinter.messagebox.showinfo'):
                choose_unknown_dialog(s.unknown_native,key,local)
            assert approve.call_count==1 and URL2 in approve.call_args.args[1]
            assert calls==[URL1,URL2]
            for source,table_no,column in ((1,2,7),(2,1,1)):
                select=out.get_by_label('\u6765\u6e90 '+str(source)+' \u89c2\u5bdf\u4f4d\u7f6e')
                expect(select.locator("option")).to_have_count(2)
                option=select.locator("option").nth(1)
                expect(option).to_contain_text('\u8868 '+str(table_no)+' \u884c 2')
                expect(option).not_to_contain_text('"111"')
                expect(option).not_to_contain_text('"999"')
                select.select_option('0')
                out.get_by_label('\u6765\u6e90 '+str(source)+' \u5217\u53f7').fill(str(column))
            for label,value in [('\u89c2\u6d4b\u91cf','CO2'),('\u65f6\u671f/\u5730\u70b9/\u6761\u4ef6','2024-05'),('\u5355\u4f4d\uff08\u65e0\u5355\u4f4d\u8bf7\u660e\u786e\u586b\u5199\uff09','ppm')]:
                out.get_by_label(label).fill(value)
            with response('compare_data') as cmp:
                out.get_by_role('button',name='\u5bf9\u7167\u9009\u5b9a\u539f\u503c').click()
            rr=cmp.value.json()
            check_result(rr)
            expect(out).to_contain_text('\u987b\u6838\u5bf9\u5b57\u6bb5\uff1a\u7edf\u8ba1\u533a\u95f4')
            expect(out).to_contain_text('\u539f\u6587\u660e\u786e\u53e3\u5f84\u7684\u6587\u5b57\u4e0d\u540c')
            expect(out).to_contain_text('\u8868 2 \u884c 2 \u5217 7\uff08Value\uff09')
            expect(out).to_contain_text('\u8868 1 \u884c 2 \u5217 1\uff08Value\uff09')
            expect(out).to_contain_text('\u540c\u4e00\u8868 2 \u884c 2 \u5217 6 Statistical interval\uff1a2024-05-01/2024-05-15')
            expect(out).to_contain_text('\u540c\u4e00\u8868 1 \u884c 2 \u5217 3 Statistical interval\uff1a2024-05-01/2024-05-31')
            expect(out).to_contain_text('\u6240\u9009\u539f\u503c\u5b57\u9762\u76f8\u540c\uff0c\u4e0d\u4ee3\u8868\u53e3\u5f84\u76f8\u540c\u3002')
            expect(out).to_contain_text('\u6765\u6e90\u5173\u7cfb\u672a\u77e5\u3002')
            expect(out).to_contain_text('\u4e0d\u4f5c\u4e3a\u72ec\u7acb\u53ef\u4fe1\u5f15\u7528\u3002')
            for value in rr['observations']:
                for keyname in ('body_sha256','header_sha256','passage_sha256'):
                    expect(out).to_contain_text(value[keyname])
            assert calls==[URL1,URL2] and not errors
            out.get_by_label('\u89c2\u6d4b\u91cf').fill('other')
            expect(out).not_to_contain_text('\u987b\u6838\u5bf9\u5b57\u6bb5\uff1a\u7edf\u8ba1\u533a\u95f4')
            page.click('#unknown-cancel')
            expect(out).to_be_empty()
            result=page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,action='status',id=key),headers={'Origin':origin})
            assert result.status==409 and calls==[URL1,URL2]
            print('Edge '+browser.version+' actual workbench: duplicate Value/value columns with 111/999 rejected, only original table 2/1 offered; reordered value columns 7/1 both 426.70; different explicit intervals at 6/3 marked pending and comparison insufficient, complete exact body/header/row SHA; sources unknown, no proven independence, 2 explicit synthetic GETs/0 compare or cancel extra reads, input edit cleared result, cancel 409, JS errors=0, no actual model.')
            print(__import__('json').dumps(rr,ensure_ascii=True,indent=2))
            browser.close()
    finally:
        local.destroy();http.shutdown();http.server_close()
