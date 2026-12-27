"""真实 Edge + 本地隔离 HTTP，合成 Bing/百度页面。无公网和模型。"""
from pathlib import Path
import os,sys,tempfile,threading,time
from urllib.parse import urlsplit,parse_qs
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=root) as tmp:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
    import server as s,public_web as web
    s.initialize()
    calls=[]
    web.network=lambda:1
    def fetch(url,route,guard,events):
        guard();calls.append(url)
        u=urlsplit(url)
        if u.hostname=='cn.bing.com':
            word=parse_qs(u.query)['q'][0]
            html='<title>Bing fixture</title>'
            if word=='eligible':
                html+='<h2><a href="https://docs.python.org/3/">Python eligible</a></h2>'
        elif u.hostname=='www.baidu.com':
            word=parse_qs(u.query)['wd'][0]
            html='<title>百度安全验证</title>' if word=='challenge' else '<title>百度 fixture</title>'
            if word=='normal':
                html+='<div class="result" mu="https://docs.python.org/test"><h3><a href="https://www.baidu.com/link?x=1">Python fallback</a></h3></div><h2><a href="https://www.baidu.com/link?x=2">opaque redirect</a></h2>'
        elif u.hostname=='docs.python.org':
            html='<title>Fixture</title><p>normal public document matching synthetic page read.</p>'
        else:
            raise AssertionError(url)
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
        guard();return html
    web.fetch=fetch
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            page=browser.new_page();page.set_default_timeout(5000)
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(origin+'/agent')
            page.locator('#desk-query').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#desk-status')
            output=page.locator('#desk-output')
            def start(word):
                before=len(calls)
                page.fill('#desk-query',word)
                page.click('#desk-next')
                expect(state).to_contain_text(word)
                assert len(calls)==before
                with page.expect_response('**/api/agent/research-desk') as response:
                    page.click('#desk-next')
                r=response.value
                data=r.json()
                assert r.ok and len(calls)==before+1 and 'cn.bing.com' in calls[-1]
                return data,r.request.post_data_json
            def confirm():
                with page.expect_response('**/api/agent/research-desk') as response:
                    page.click('#desk-next')
                return response.value
            def replay(payload):
                return page.request.post(origin+'/api/agent/research-desk',data=payload,headers={'Origin':origin})
            data,request=start('normal')
            expect(state).to_contain_text('另向百度')
            assert data['fallback']['query']=='normal' and len(calls)==1
            r=confirm()
            assert r.ok and r.json()['discovery_only'] and r.json()['sources']==[]
            expect(output).to_contain_text('Python fallback')
            expect(output).not_to_contain_text('opaque redirect')
            assert len(calls)==2 and 'www.baidu.com' in calls[-1]
            assert replay(r.request.post_data_json).status==409 and len(calls)==2
            # 明确原页只预填，直到已有单独两步确认才请求。
            output.locator('button').click()
            expect(page.locator('#direct-url')).to_have_value('https://docs.python.org/test')
            assert len(calls)==2
            page.click('#direct-next')
            expect(page.locator('#direct-state')).to_contain_text('https://docs.python.org/test')
            assert len(calls)==2
            page.click('#direct-next')
            expect(page.locator('#direct-output')).to_contain_text('normal public document')
            assert len(calls)==3
            # Bing 已有 eligible 时不显示百度入口，也拒伪造操作。
            data,request=start('eligible')
            assert 'fallback' not in data
            assert replay(dict(action='baidu',id=request['id'],session=request['session'],nonce='x')).status==409
            page.click('#desk-cancel')
            # 取消前无额外请求；已取消票据无法确认。
            data,request=start('cancel')
            payload=dict(action='baidu',id=request['id'],session=request['session'],nonce=data['fallback']['nonce'])
            page.click('#desk-cancel')
            expect(state).to_contain_text('取消')
            assert replay(payload).status==409
            assert len(calls)==5
            # 过期票据无法发送百度。
            data,request=start('expire')
            with s.research_desk.lock:
                s.research_desk.jobs[request['id']]['until']=time.monotonic()-1
            r=confirm();assert r.status==409 and len(calls)==6
            # 验证挑战仅一次并停止，无合格结果同样不读取。
            data,request=start('challenge')
            r=confirm();assert r.status==503 and len(calls)==8
            assert replay(r.request.post_data_json).status==409 and len(calls)==8
            data,request=start('empty')
            r=confirm();assert r.ok and r.json()['hits']==[] and r.json()['sources']==[]
            expect(state).to_contain_text('没有合格结果')
            assert len(calls)==10 and not errors
            print("Edge: preview 0 network, Bing eligible reject, separate Baidu confirmation once, explicit URL prefill 0 and separate read 1, cancel/expire/replay 409, challenge 503, empty no source, JS errors 0")
            browser.close()
    finally:http.shutdown();http.server_close()
