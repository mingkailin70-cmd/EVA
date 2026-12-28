"""复用实际工作台和本机选择器；隐藏Edge/Tk，合成原站响应，不公网。"""
from pathlib import Path
import os,sys,tempfile,threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
import tkinter as tk
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/'tests'))
from test_statistical_method_compare import DATA,URL1,URL2,read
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
            out.get_by_label('来源 1 观察位置').select_option('0')
            out.get_by_label('来源 2 观察位置').select_option('0')
            out.get_by_label('来源 1 列号').fill('5')
            out.get_by_label('来源 2 列号').fill('5')
            for label,value in [('观测量','CO2'),('时期/地点/条件','2024-05'),('单位（无单位请明确填写）','ppm')]:
                out.get_by_label(label).fill(value)
            with response('compare_data') as cmp:
                out.get_by_role('button',name='对照选定原值').click()
            rr=cmp.value.json()
            assert rr['comparison']=='insufficient' and rr['literal_relation']=='literal_equal' and rr['sources']==[] and rr['relation']=='unknown'
            assert rr['context_differences']==['statistical_method'] and rr['context_status']=='explicit_metadata_difference'
            assert rr['observations'][0]['body_sha256']==digest(DATA[URL1].encode())
            assert rr['observations'][1]['body_sha256']==digest(DATA[URL2].encode())
            expect(out).to_contain_text('原文明确口径的文字不同，不能作为同口径数据；待核。')
            expect(out).to_contain_text('须核对字段：统计方法')
            expect(out).to_contain_text('表 1 行 2 列 5（月均）')
            expect(out).to_contain_text('表 1 行 2 列 5（月末）')
            expect(out).to_contain_text('月均（观测值列标题，统计方法原文）')
            expect(out).to_contain_text('月末（观测值列标题，统计方法原文）')
            assert [v['value'] for v in rr['observations']]==['426.70','426.70']
            assert all(v['header_sha256'] for v in rr['observations'])
            assert calls==[URL1,URL2] and not errors
            out.get_by_label('观测量').fill('other')
            expect(out).not_to_contain_text('须核对字段：统计方法')
            page.click('#unknown-cancel')
            expect(out).to_be_empty()
            result=page.request.post(origin+'/api/agent/unknown-native',data=dict(session=owner,action='status',id=key),headers={'Origin':origin})
            assert result.status==409
            print('Edge '+browser.version+': actual workbench + hidden Tk synthetic native approvals, same task, 2 explicit synthetic GETs, 0 automatic reads, 2 independent fixture SHA checks, same MLO station, 2024-05, ppm, both literal 426.70; selected monthly mean vs month-end headers produce explicit statistical method mismatch, no same-context comparison; table positions/body/header/row SHA, no independence, cancel cleared, JS errors=0; no real source or model.')
            browser.close()
    finally:
        local.destroy();http.shutdown();http.server_close()
